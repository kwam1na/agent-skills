import { test, expect, type Page } from "@playwright/test";
import { execFileSync } from "node:child_process";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";

// The plan chapter's Decisions fold, laid out: its "Open all" shares the title's row, so a click on either must reach the
// one it is on. The page lane's jsdom lays nothing out, so it can't see one lying over the other.
const at = (path: string) => fileURLToPath(new URL(`../../../../tests/${path}`, import.meta.url));

async function open(page: Page) {
  const { document, plan } = JSON.parse(readFileSync(at("fixtures/delivery-views/hosted/valid-plan-decisions.json"), "utf8"));
  const body = execFileSync(process.env.PYTHON || "python3", ["-B", at("delivery_views_page/page_tools.py")],
    { input: JSON.stringify({ page: { document: { state: document.state, journal: document.journal }, plan: plan.plan } }), encoding: "utf8", maxBuffer: 64 * 1024 * 1024 });
  await page.emulateMedia({ reducedMotion: "reduce" });
  await page.route("http://plan.test/**", (route) => route.fulfill({ contentType: "text/html", body }));
  await page.goto("http://plan.test/#plan");
}

test("the Decisions fold shuts and opens by a click on its title, and Open all keeps its own", async ({ page }) => {
  await open(page);
  const fold = page.locator('#plan .plan-fold[data-fold="decisions"]');
  const title = fold.locator(":scope > summary");
  // The lead made a call on a kept decision, so it starts open.
  await expect(fold).toHaveAttribute("open", "");
  await title.click();
  await expect(fold).not.toHaveAttribute("open");
  await title.click();
  await expect(fold).toHaveAttribute("open", "");
  await fold.locator(".pf-called").click();
  await expect(fold).not.toHaveAttribute("open");
  await title.click();
  const all = fold.locator(".pd-all"), opened = fold.locator("details[open]");
  // Its one decision with anything to open is the one that started open.
  await expect(all).toHaveText("Close all");
  await all.click();
  await expect(opened).toHaveCount(0);
  await all.click();
  await expect(opened).toHaveCount(1);
  await expect(fold).toHaveAttribute("open", "");
});
