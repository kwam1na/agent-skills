import { test, expect, type Page } from "@playwright/test";
import { execFileSync } from "node:child_process";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";

// The machine on the local line map, laid out: a grid of its slots on a desktop, a bar a claim on a phone and on a
// machine of more slots than columns can be read in, in both themes. This lane lays pages out, and the page lane's
// jsdom can't. The page is the local one: a hosted page is never sent the machine.
const at = (path: string) => fileURLToPath(new URL(`../../../../tests/delivery_views_page/${path}`, import.meta.url));
const READ_AT = "2027-01-15T08:00:00Z";
type Claim = { label: string; slots: number };
type Machine = { capacity: number; running: Claim[]; waiting: Claim[] };
const LONG = "tests.test_a_module_with_a_long_unbroken_name_that_no_phone_is_wide_enough_for";

function machine(change: (block: Machine) => void = () => {}): Machine {
  const block = JSON.parse(readFileSync(at("machine-block.json"), "utf8")) as Machine;
  change(block);
  return block;
}

async function open(page: Page, block: Machine, colorScheme: "light" | "dark" = "light") {
  const document = { state: { schemaVersion: "delivery-state/1", version: 1, meta: { headline: "Machine", updatedAt: READ_AT },
    lanes: [], queue: [], planned: [{ subject: "APP-21", title: "Work", lane: null, stage: "building" }], finish: [], followups: [], leases: [] }, journal: [] };
  const body = execFileSync(process.env.PYTHON || "python3", ["-B", at("page_tools.py")],
    { input: JSON.stringify({ page: { document, machine: block } }), encoding: "utf8", maxBuffer: 64 * 1024 * 1024 });
  await page.emulateMedia({ colorScheme, reducedMotion: "reduce" });
  await page.clock.setFixedTime(new Date(READ_AT));
  await page.route("http://machine.test/**", (route) => route.fulfill({ contentType: "text/html", body }));
  await page.goto("http://machine.test/#machine");
  await expect(page.locator("#machine h2")).toBeVisible();
}

/** Each claim's box, the grid's, and how far anything in the chapter reaches past the page. */
const laid = (page: Page) => page.evaluate(() => {
  const box = (node: Element) => { const { left, top, width } = node.getBoundingClientRect(); return { left, top, width }; };
  const chapter = document.querySelector("#machine")!;
  const past = [...chapter.querySelectorAll("*")].filter((node) => node.getBoundingClientRect().right > innerWidth + 0.5).length;
  return { grid: box(chapter.querySelector(".mc-grid")!), claims: [...chapter.querySelectorAll(".mc-claim")].map(box), past,
    // The share of its row each claim's bar fills, in hundredths: null where it draws none, and 0 for one with no fill.
    bars: [...chapter.querySelectorAll(".mc-claim")].map((claim) => {
      const bar = getComputedStyle(claim, "::after");
      return bar.content === "none" ? null : bar.backgroundImage === "none" ? 0 : Math.round(parseFloat(bar.backgroundSize));
    }),
    narrow: getComputedStyle(chapter.querySelector(".mc-narrow") ?? chapter).display, scroll: document.documentElement.scrollWidth - innerWidth };
});

test("each claim takes its share of the slots across one row on a desktop, and a row of its own on a phone", async ({ page }, info) => {
  const phone = info.project.name === "mobile";
  await open(page, machine((block) => { block.running[2].label = LONG; block.waiting[0].label = LONG; }));
  const { grid, claims, bars, past, narrow, scroll } = await laid(page);
  expect([past, scroll]).toEqual([0, 0]);
  expect(bars).toEqual(phone ? [60, 30, 10] : [null, null, null]);
  if (phone) {
    expect(page.viewportSize()!.width).toBe(390);
    for (const claim of claims) expect(Math.abs(claim.width - grid.width)).toBeLessThan(1);
    expect(new Set(claims.map((claim) => claim.top)).size).toBe(3);
    expect(narrow).toBe("none");
    // On a phone every claim says all its words in its own row.
    await expect(page.locator(".mc-claim .mc-owner")).toHaveText(["APP-10 · APP-14b · shop · 6 slots", "APP-20 · shop · 3 slots", "no delivery · shop · 1 slot"]);
    for (const time of await page.locator(".mc-claim .mc-time").all()) await expect(time).toBeVisible();
  } else {
    expect(new Set(claims.map((claim) => claim.top)).size).toBe(1);
    const column = (grid.width - 9 * 4) / 10;
    expect(claims.map((claim) => Math.round((claim.width + 4) / (column + 4)))).toEqual([6, 3, 1]);
    // The claim too narrow for its words has them on its row under the grid.
    await expect(page.locator(".mc-narrow .mc-owner")).toBeVisible();
    await expect(page.locator(".mc-claim.is-narrow .mc-owner")).toBeHidden();
  }
});

test("a machine of twenty-four slots draws a bar a claim, each as wide as the page", async ({ page }) => {
  await open(page, machine((block) => { block.capacity = 24; block.running[0].slots = 14; }));
  const { grid, claims, bars, past, scroll } = await laid(page);
  expect([past, scroll]).toEqual([0, 0]);
  expect(bars).toEqual([58, 13, 4]);
  expect(new Set(claims.map((claim) => claim.top)).size).toBe(3);
  for (const claim of claims) expect(Math.abs(claim.width - grid.width)).toBeLessThan(1);
});

test("both themes give the panel their own wash, wait and held colours", async ({ page }, info) => {
  const colours = async (scheme: "light" | "dark") => {
    await open(page, machine(), scheme);
    return page.evaluate(() => {
      const of = (selector: string) => getComputedStyle(document.querySelector(selector)!);
      return { wash: of(".mc-claim.is-most").backgroundImage, wait: of(".mc-time.is-wait").color, waited: of(".mc-waited.is-wait").color,
        held: of(".mc-figure.is-held").color, sheet: of(".mc-sheet").backgroundColor };
    });
  };
  const light = await colours("light"), dark = await colours("dark");
  expect([light.wait, dark.wait]).toEqual(["rgb(148, 100, 20)", "rgb(224, 173, 85)"]);
  expect([light.held, dark.held]).toEqual(["rgb(185, 61, 34)", "rgb(242, 128, 95)"]);
  expect([light.waited, dark.waited]).toEqual([light.wait, dark.wait]);
  expect(light.sheet).not.toBe(dark.sheet);
  if (info.project.name !== "mobile") {
    expect(light.wash).toContain("rgb(235, 242, 255)");
    expect(dark.wash).toContain("rgb(28, 36, 51)");
  }
});
