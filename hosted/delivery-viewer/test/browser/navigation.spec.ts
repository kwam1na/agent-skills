import { test, expect, type BrowserContext, type Page } from "@playwright/test";
import { readFileSync } from "node:fs";
import { createHash, randomBytes } from "node:crypto";
import { credentials, startServer } from "../launcher.mjs";

// Moving between a hosted hub and its deliveries reads as one view changing: the shared stylesheets opt both pages into
// cross-document view transitions, and the corner and the page's title carry names, so they move in place while the
// rest cross-fades. The hub links to a delivery, and a delivery's crumb back to its hub, only at an https address, while
// the local server answers at a loopback http one: a move follows the drawn link's path within that origin, as the
// reader's click on it would on a deployed viewer. Routing the pages through an https address instead takes the
// browser's cache away, and with every asset cold Chromium revealed the next page with no transition (see the move
// below).

const [{ repository, token }] = credentials;
const SITE = "https://deliveries.test";
const hash = (value: string) => createHash("sha256").update(value).digest("hex");
const fixture = (name: string) =>
  JSON.parse(readFileSync(new URL(`../../../../tests/fixtures/delivery-views/hosted/${name}`, import.meta.url), "utf8"));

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

/** A hub whose first line opens a delivery, and that delivery, whose crumb opens the hub, as the local server serves them. */
async function publishPair() {
  const hubId = randomBytes(32).toString("hex");
  const deliveryId = randomBytes(32).toString("hex");
  const program = fixture("program/valid-releasing.json");
  program.lines[0].href = `${SITE}/d/${deliveryId}`;
  await publish(hubId, program, "program.admin", "program-hub/1");
  const line = fixture("valid-program-link.json");
  line.view.program.href = `${SITE}/p/${hubId}`;
  await publish(deliveryId, line, "APP-1", "delivery-line-map/3");
  return { hub: `${origin}/p/${hubId}`, delivery: `${origin}/d/${deliveryId}` };
}

/** Notes, in every page the context opens, what that page's reveal says of the move into it. */
async function watchReveals(context: BrowserContext) {
  // What each page's reveal says of the move into it: whether a view transition ran, whether it started (a name two
  // elements share skips it), the parts it moved in place (a group animates only for a name both pages hold), and every
  // name it captured from either page.
  await context.addInitScript(() => {
    const scope = window as unknown as { revealed?: Revealed };
    addEventListener("pagereveal", (event) => {
      const transition = (event as Event & { viewTransition: ViewTransition | null }).viewTransition;
      const revealed: Revealed = { transition: Boolean(transition), ready: null, moved: [], captured: [] };
      scope.revealed = revealed;
      transition?.ready.then(() => {
        const pseudos = document.documentElement.getAnimations({ subtree: true })
          .map((animation) => (animation.effect as KeyframeEffect | null)?.pseudoElement ?? "");
        const named = (prefix: string) => [...new Set(pseudos.filter((pseudo) => pseudo.startsWith(prefix))
          .map((pseudo) => pseudo.slice(pseudo.indexOf("(") + 1, -1)))].sort();
        Object.assign(revealed, { ready: true, moved: named("::view-transition-group("), captured: named("::view-transition-") });
      }, () => { revealed.ready = false; });
    });
  });
}

type Revealed = { transition: boolean; ready: boolean | null; moved: string[]; captured: string[] };

/** The page once drawn: its corner holds the theme switch, and its title is there. */
async function drawn(page: Page) {
  await expect(page.locator(".corner .theme-switch")).toBeVisible();
  await expect(page.locator("h1.title")).toBeVisible();
}
/** Moves to the page a drawn link opens: the link's own path, within this origin, as a push from the page itself. */
async function follow(page: Page, link: string, to: string) {
  const href = await page.locator(link).getAttribute("href");
  expect(href).toBe(`${SITE}${new URL(to).pathname}`);
  await page.evaluate((path) => location.assign(path), new URL(href!).pathname);
  await page.waitForURL(to);
  await drawn(page);
}
const revealed = (page: Page) => page.evaluate(() => (window as unknown as { revealed?: Revealed }).revealed ?? null);
const named = (page: Page) => page.evaluate(() => {
  const name = (selector: string) => [...document.querySelectorAll(selector)].map((node) => getComputedStyle(node).viewTransitionName);
  return { corner: name(".corner"), title: name("h1.title") };
});

test("the hosted hub and delivery name their corner and title for the move between them", async ({ page }) => {
  const { hub, delivery } = await publishPair();
  await page.goto(hub);
  await drawn(page);
  expect(await named(page)).toEqual({ corner: ["page-corner"], title: ["page-title"] });
  await page.goto(delivery);
  await drawn(page);
  expect(await named(page)).toEqual({ corner: ["page-corner"], title: ["page-title"] });
});

test("under reduced motion, moving between the hub and a delivery runs no view transition", async ({ page, context }) => {
  // The suite's default is `reduce`.
  expect(await page.evaluate(() => matchMedia("(prefers-reduced-motion: reduce)").matches)).toBe(true);
  await watchReveals(context);
  const { hub, delivery } = await publishPair();
  await page.goto(hub);
  await drawn(page);
  // The hub's closed lines fold into one row: show them, then follow line 1's.
  await page.locator(".fold-show").click();
  await follow(page, "#line-1 .line-open", delivery);
  expect(await revealed(page)).toEqual({ transition: false, ready: null, moved: [], captured: [] });
  await follow(page, ".crumb a.crumb-program", hub);
  expect(await revealed(page)).toEqual({ transition: false, ready: null, moved: [], captured: [] });
});

test.describe("with motion allowed", () => {
  test.use({ reducedMotion: "no-preference" });

  test("moving from the hub to a delivery and back runs one view transition, the corner and title moving in place", async ({ page, context }) => {
    await watchReveals(context);
    const { hub, delivery } = await publishPair();
    // The reader has been on both pages before, so each page's assets are in the browser's cache. A first move onto a
    // delivery whose stylesheet and viewer script both still come over the network can reveal it with no transition in
    // Chromium ("ViewTransition opt-in disabled"): what the shell does about that is the shell's, not the stylesheet's.
    await page.goto(delivery);
    await drawn(page);
    await page.goto(hub);
    await drawn(page);
    // A first load is no move.
    expect(await revealed(page)).toEqual({ transition: false, ready: null, moved: [], captured: [] });
    // The corner, on both pages, moves in place; the title is captured from each page that has drawn it by the reveal
    // (a page drawn from the cut it was served with has), and the rest cross-fades as the root.
    const moved = { transition: true, ready: true, moved: expect.arrayContaining(["page-corner", "root"]),
      captured: ["page-corner", "page-title", "root"] };
    // The hub's closed lines fold into one row: show them, then follow line 1's.
    await page.locator(".fold-show").click();
    await follow(page, "#line-1 .line-open", delivery);
    await expect.poll(() => revealed(page)).toEqual(moved);
    // The crumb back up to the hub, and the browser's own back, move the same way.
    await follow(page, ".crumb a.crumb-program", hub);
    await expect.poll(() => revealed(page)).toEqual(moved);
    await page.goBack();
    await page.waitForURL(delivery);
    await drawn(page);
    await expect.poll(() => revealed(page)).toEqual(moved);
  });
});
