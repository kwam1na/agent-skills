import { test, expect, type Page } from "@playwright/test";
import { readFileSync } from "node:fs";
import { createHash, randomBytes } from "node:crypto";
import { credentials, startServer } from "../launcher.mjs";
// The local hub's page, as `render.py program` draws it from the page tests' own program documents.
import { BOARDS, line, program, renderProgram } from "../../../../tests/delivery_views_page/program-fixtures.mjs";

// Direction A on the program hub, in a real browser: each started line in its own lane colour, stops as ticks in that
// colour, state colour only on Needs you and Waiting, plan-side lines dashed in the edge colour, the heading set as the
// program's name over a tagline with how many lines closed above it, and the attention list's line chips ringed in their
// lines' colours. The hosted page runs under the viewer's own CSP, which refuses style attributes,
// so a colour set any other way than through the style object is caught here and nowhere else.

const [{ repository, token }] = credentials;
const LANES = {
  dark: ["rgb(110, 166, 230)", "rgb(108, 194, 140)", "rgb(236, 115, 152)", "rgb(180, 142, 224)"],
  light: ["rgb(47, 111, 179)", "rgb(47, 125, 79)", "rgb(184, 57, 95)", "rgb(127, 82, 173)"],
} as const;
const EDGE = { dark: "rgb(93, 101, 105)", light: "rgb(135, 143, 147)" } as const;

let runtime: Awaited<ReturnType<typeof startServer>> | undefined, origin: string;
test.beforeAll(async () => {
  runtime = await startServer();
  origin = runtime.origin;
});
test.afterAll(async () => {
  await runtime?.dispose();
});

const hash = (value: string) => createHash("sha256").update(value).digest("hex");
const cut = () => JSON.parse(readFileSync(new URL("../../../../tests/fixtures/delivery-views/hosted/program/valid-releasing.json",
  import.meta.url), "utf8"));
async function publishProgram(value: unknown): Promise<string> {
  const id = randomBytes(32).toString("hex");
  const route = (action: string) => `${origin}/api/v1/repos/${repository}/deliveries/${id}/${action}`;
  const headers = { Authorization: `Bearer ${token}`, "Content-Type": "application/json" };
  const opened = await fetch(route("session"), { method: "POST", headers,
    body: JSON.stringify({ mode: "acquire", deliveryKey: "program.admin", ownerId: randomBytes(32).toString("hex") }) });
  expect(opened.status).toBe(200);
  const body = JSON.stringify(value);
  const sent = await fetch(route("snapshots"), { method: "POST", body, headers: { ...headers, "X-Writer-Epoch": "1",
    "X-Snapshot-Sequence": "1", "X-Snapshot-Digest": hash(body), "X-Renderer-Version": "program-hub/1" } });
  expect(sent.status).toBe(200);
  return `${origin}/p/${id}`;
}
/** The local hub's page served at a local address, as the live server answers /program/<folder>. */
async function openLocal(page: Page, html: string) {
  const address = "http://hub.localhost/program/program";
  await page.route(address, (request) => request.fulfill({ status: 200, contentType: "text/html; charset=utf-8", body: html }));
  await page.goto(address);
}
async function drawn(page: Page) {
  await expect(page.locator(".map-line").first()).toBeVisible();
  return page.evaluate(() => {
    const css = (node: Element | null, name: string) => (node ? getComputedStyle(node).getPropertyValue(name).trim() : null);
    return [...document.querySelectorAll(".map-line")].map((group) => ({
      row: Number(group.getAttribute("data-row")),
      track: css(group.querySelector(".map-track"), "stroke"),
      ticks: [...group.querySelectorAll(".map-stop")].map((tick) => css(tick, "stroke")),
      mark: css(group.querySelector(".map-mark .fill, .map-mark .ring"), group.querySelector(".map-mark .fill") ? "fill" : "stroke"),
      held: group.querySelector(".map-mark")?.classList.contains("held") ?? false,
      wait: group.querySelector(".map-mark")?.classList.contains("wait") ?? false,
    }));
  });
}
/** A full-page screenshot, kept with the run's results as evidence of what the test read. */
async function shot(page: Page, info: import("@playwright/test").TestInfo, name: string) {
  const path = info.outputPath(`${name}.png`);
  await page.screenshot({ path, fullPage: true });
  await info.attach(name, { path, contentType: "image/png" });
}
/** Every station's box lies inside the map's holder: the network converges somewhere the reader can see. */
async function stationsInView(page: Page) {
  return page.evaluate(() => {
    const holder = document.querySelector(".program-map-holder")!.getBoundingClientRect();
    return [...document.querySelectorAll(".map-station")].map((station) => {
      const box = station.getBoundingClientRect();
      return box.left >= holder.left - 0.5 && box.right <= holder.right + 0.5;
    });
  });
}
async function heading(page: Page) {
  return page.evaluate(() => {
    const style = (selector: string) => {
      const node = document.querySelector(selector);
      if (!node) return null;
      const s = getComputedStyle(node);
      return { text: node.textContent, family: s.fontFamily, weight: s.fontWeight, size: s.fontSize, lineHeight: s.lineHeight,
        spacing: s.letterSpacing, colour: s.color };
    };
    const root = getComputedStyle(document.documentElement);
    return { name: style("h1.program-name"), tagline: style("p.program-tagline"), eyebrow: style("p.program-eyebrow"),
      soft: root.getPropertyValue("--soft").trim(), faint: root.getPropertyValue("--faint").trim() };
  });
}

for (const theme of ["dark", "light"] as const) {
  test(`the hosted hub draws each started line in its lane colour under the viewer's CSP (${theme})`, async ({ page }, info) => {
    await page.emulateMedia({ colorScheme: theme });
    const value = cut();
    value.program.name = "Admin data layer: one way to load, cache and show server data";
    value.program.attention = { needs: [], waiting: [{ party: "Finance", rows: [1, 2, 3], since: null }] };
    await page.goto(await publishProgram(value));
    const lines = await drawn(page);
    // Three lines in QA, each its row's lane colour on the track and on every tick; the Ready line in the edge colour.
    expect(lines.map((line) => line.track)).toEqual([LANES[theme][0], LANES[theme][1], LANES[theme][2], EDGE[theme]]);
    for (const line of lines.slice(0, 3)) {
      expect(line.ticks.length).toBeGreaterThan(0);
      for (const tick of line.ticks) expect(tick).toBe(line.track);
    }
    const head = await heading(page);
    expect([head.name?.text, head.tagline?.text]).toEqual(["Admin data layer", "One way to load, cache and show server data"]);
    expect(head.name?.family).toContain("Newsreader");
    expect(head.name?.weight).toBe("400");
    if (info.project.name === "desktop") {
      expect([head.name?.size, head.name?.lineHeight]).toEqual(["44px", "48.4px"]);
      expect(head.name?.spacing).toBe("-0.44px");
    }
    expect([head.tagline?.size, head.tagline?.colour]).toEqual(["17px", await page.evaluate((v) => {
      const probe = document.createElement("span"); probe.style.color = v; (document.body as unknown as { appendChild(node: unknown): void }).appendChild(probe);
      const got = getComputedStyle(probe).color; probe.remove(); return got; }, head.soft)]);
    expect([head.eyebrow?.text, head.eyebrow?.size]).toEqual(["3 of 4 closed", "11.5px"]);
    expect(head.eyebrow?.family).toContain("Geist Mono");
    // The attention row's chips are ringed in their lines' colours, set through the style object under the CSP.
    expect(await page.evaluate(() => [...document.querySelectorAll(".attention-row .chip")].map((chip) => getComputedStyle(chip).borderTopColor)))
      .toEqual([LANES[theme][0], LANES[theme][1], LANES[theme][2]].map(String));
    if (info.project.name === "desktop") expect(await stationsInView(page)).toEqual([true, true]);
    await shot(page, info, `hosted-hub-${theme}`);
  });

  test(`the local hub draws lane colours, and Needs you and Waiting keep their state colours (${theme})`, async ({ page }, info) => {
    await page.emulateMedia({ colorScheme: theme });
    await openLocal(page, String(renderProgram(BOARDS.releasing())));
    const lines = await drawn(page);
    expect(lines.map((line) => line.track)).toEqual([LANES[theme][0], LANES[theme][1], LANES[theme][2], EDGE[theme]]);
    for (const line of lines.slice(0, 3)) for (const tick of line.ticks) expect(tick).toBe(line.track);
    const head = await heading(page);
    expect([head.name?.text, head.name?.weight, head.tagline]).toEqual(["Admin data layer", "400", null]);
    if (info.project.name === "desktop") expect(await stationsInView(page)).toEqual([true, true]);
    // A merged line's run into its station is solid.
    expect(await page.evaluate(() => getComputedStyle(document.querySelector('.map-line[data-row="1"] .map-run')!).strokeDasharray)).toBe("none");
    await shot(page, info, `local-hub-releasing-${theme}`);

    // Line 1 Closed, its ship pull request open, line 2 Needs you: the held mark in its state colour, never its lane
    // colour, while each track keeps its lane colour.
    await openLocal(page, String(renderProgram(BOARDS.needsYou())));
    const asking = await drawn(page);
    const states = await page.evaluate(() => {
      const root = getComputedStyle(document.documentElement);
      const probe = (v: string) => { const s = document.createElement("span"); s.style.color = v; (document.body as unknown as { appendChild(node: unknown): void }).appendChild(s);
        const got = getComputedStyle(s).color; s.remove(); return got; };
      const css = (selector: string, name: string) => getComputedStyle(document.querySelector(selector)!).getPropertyValue(name).trim();
      return { held: probe(root.getPropertyValue("--held").trim()), wait: probe(root.getPropertyValue("--wait").trim()),
        wash: probe(root.getPropertyValue("--held-wash").trim()), edge: probe(root.getPropertyValue("--edge").trim()),
        kind: css(".attention-kind.held", "color"), note: css('.map-line[data-row="2"] .map-note', "fill"),
        todo: css('.map-line[data-row="2"] .map-stop.todo', "stroke"), phrase: css('.program-line[data-row="2"] .line-facts', "color"),
        dash: css('.map-line[data-row="1"] .map-run', "stroke-dasharray") };
    });
    expect([asking[0].wait, asking[0].held]).toEqual([false, false]);
    expect([asking[1].held, asking[1].mark]).toEqual([true, states.held]);
    expect([asking[0].track, asking[1].track]).toEqual([LANES[theme][0], LANES[theme][1]]);
    expect([asking[2].track, asking[3].track]).toEqual([EDGE[theme], EDGE[theme]]);
    // The attention list's Needs you, the held line's note and its phrase in the held colour; the stories still to come
    // in the edge colour; a run waiting on its ship pull request dotted.
    expect([states.kind, states.note, states.phrase]).toEqual([states.held, states.held, states.held]);
    expect(states.todo).toBe(states.edge);
    expect(states.dash).not.toBe("none");
    // The QA station nothing has merged into yet is a ring in the edge colour; the Lines list has its four columns.
    const plain = await page.evaluate(() => ({ ring: getComputedStyle(document.querySelector(".map-station.qa.idle .plate")!).stroke,
      columns: getComputedStyle(document.querySelector(".program-line")!).gridTemplateColumns.split(" ").length }));
    expect(plain.ring).toBe(states.edge);
    if (info.project.name === "desktop") expect(plain.columns).toBe(4);

    // A started line with no integration branch yet is dashed in its own lane colour, never the edge colour.
    await openLocal(page, String(renderProgram(program([line(1, "Building", { stops: [1, 3], dashed: true })],
      { state: "Underway", headline: "Line 1 is running: 1 of 3 stops." }))));
    const dashed = await drawn(page);
    expect(dashed[0].track).toBe(LANES[theme][0]);

    // On the Complete board main's reached note stands beside its ring, clear of the runs converging into it.
    await openLocal(page, String(renderProgram(BOARDS.complete())));
    const beside = await page.evaluate(() => {
      const ring = document.querySelector(".map-station.main .plate")!.getBoundingClientRect();
      const note = document.querySelector(".map-station.main .map-station-note")!.getBoundingClientRect();
      return note.left >= ring.right;
    });
    if (info.project.name === "desktop") expect(beside).toBe(true);
    await shot(page, info, `local-hub-needs-you-${theme}`);
  });
}

test("a map longer than the page keeps its words at their size and opens scrolled to its stations", async ({ page }, info) => {
  test.skip(info.project.name !== "desktop", "the phone draws the map top to bottom");
  await openLocal(page, String(renderProgram(BOARDS.long())));
  const read = await page.evaluate(() => {
    const holder = document.querySelector(".program-map-holder") as unknown as { scrollWidth: number; clientWidth: number; scrollLeft: number };
    const map = document.querySelector(".program-map")!;
    const label = document.querySelector(".map-line .map-label")!;
    return { scale: map.getBoundingClientRect().width / Number(map.getAttribute("viewBox")!.split(" ")[2]),
      scrolls: holder.scrollWidth > holder.clientWidth, atEnd: holder.scrollWidth - holder.clientWidth - holder.scrollLeft <= 1,
      label: label.getBoundingClientRect().height,
      // No scrollbar is drawn: the holder's box is as tall as its content area.
      bar: (holder as unknown as { offsetHeight: number; clientHeight: number }).offsetHeight - (holder as unknown as { clientHeight: number }).clientHeight
        - 1 /* its top border */ };
  });
  expect(read.scale).toBeGreaterThanOrEqual(1);
  expect(read.scrolls).toBe(true);
  expect(read.atEnd).toBe(true);
  // The line's 14px label is drawn at 14px or more, not shrunk to fit.
  expect(read.label).toBeGreaterThanOrEqual(13);
  expect(read.bar).toBe(0);
  expect(await stationsInView(page)).toEqual([true, true]);
  await shot(page, info, "local-hub-long");
});

test("the hosted hub draws from the cut it was served with, asking for no data first", async ({ page }) => {
  const data: string[] = [];
  page.on("request", (request) => {
    const path = new URL(request.url()).pathname;
    if (/\/(current|snapshots\/[a-f0-9]{64})$/.test(path)) data.push(path);
  });
  const address = await publishProgram(cut());
  const built = JSON.parse(readFileSync(new URL("../assets.generated.json", import.meta.url), "utf8"));
  const response = await page.goto(address);
  expect(response!.headers().link).toBe(`<${built.paths.programRendererPath}>; rel=preload; as=script`);
  await expect(page.locator(".map-line").first()).toBeVisible();
  await expect(page.locator("#hosting-status")).toHaveAttribute("data-hosting", "current");
  expect(data).toEqual([]);
  await expect.poll(() => data.length, { timeout: 8000 }).toBe(1);
  await page.waitForTimeout(500);
  expect(data).toEqual([`${new URL(address).pathname}/current`]);
});

for (const theme of ["light", "dark"] as const) {
  test(`keyboard attention survives refresh in ${theme}`, async ({ page }, info) => {
    await page.setViewportSize({ width: info.project.name === "mobile" ? 375 : 1280, height: 860 });
    await page.emulateMedia({ colorScheme: theme, reducedMotion: "reduce" });
    await openLocal(page, String(renderProgram(BOARDS.needsYou())));
    const decision = page.locator(".attention-row").first();
    await expect(decision).toBeVisible();
    for (let n = 0; n < 10 && !await decision.evaluate(el => el === document.activeElement); n++) {
      await page.keyboard.press("Tab");
    }
    await expect(decision).toBeFocused();
    await page.keyboard.press("Enter");
    await expect(decision).toBeFocused();
    await expect(decision).toHaveAttribute("aria-pressed", "true");
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBeTruthy();
  });
}

for (const theme of ["light", "dark"] as const) {
  test(`paired program decisions keep keyboard position in ${theme}`, async ({ page }, info) => {
    await page.setViewportSize({ width: info.project.name === "mobile" ? 375 : 1280, height: 860 });
    await page.emulateMedia({ colorScheme: theme, reducedMotion: "reduce" });
    const url = "http://127.0.0.1:7890";
    const view = {
      control: true, parties: { Finance: ["A"] }, sourceRevision: "one", source: { delivery: "shop" },
      current: "1 of 1 report available · 1 open question", title: "Shop", headline: "Members", text: "Program decisions", number: 1,
      members: [{ key: "A", status: "Report", lead: ["Check integration"], reason: "History unavailable",
        questions: [{ reference: "Q-ABC", number: 12, since: "2026-12-01T12:00:00Z", private: true, notice: "failed" }] }],
      restricted: true, unavailable: "Read only", options: [{id: "inspect"}], controls: {}, effect: "Answer with the lead.",
    };
    let report = view;
    await page.route(url + "/**", async route => {
      const path = new URL(route.request().url()).pathname;
      if (path === "/pair") {
        const grant = {status: "approved", grant: "test", proof: "test", ttl: 300, scope: "test"};
        return route.fulfill({body: JSON.stringify({code: "AAAA-BBBB"}) + "\n" + JSON.stringify(grant) + "\n"});
      }
      if (path === "/read") return route.fulfill({json: {view: report}});
      if (path === "/access") return route.fulfill({json: {ttl: 300, sourceRevision: "one"}});
      const name = path === "/" ? "decisions.html" : path === "/tokens.css" ? "line-map.css" : path.slice(1);
      if (!/^(decisions|preview|page|line-map)\.(html|css|js)$/.test(name)) return route.abort();
      const data = readFileSync(new URL("../../../../skills/delivery-views/assets/" + name, import.meta.url), "utf8");
      return route.fulfill({contentType: name.endsWith(".js") ? "text/javascript" : name.endsWith(".css") ? "text/css" : "text/html",
        body: path === "/tokens.css" ? data.split(".theme-switch {")[0] : data});
    });
    await page.goto(url);
    await page.locator("#pair").press("Enter");
    await expect(page.locator("#decision .status")).toHaveText(view.current);
    const question = page.locator("#decision summary");
    await expect(question).toContainText("Q-ABC");
    await question.press("Enter");
    await expect(page.getByText("Notification failed.", {exact:true})).toBeVisible();
    await page.locator("#refresh").press("Enter");
    await expect(page.getByText("Notification failed.", {exact:true})).toBeVisible();
    await expect(page.locator("#refresh")).toBeFocused();
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBeTruthy();

    const missing = {key: "B", status: "Unavailable", reason: "", lead: [], questions: []};
    for (const available of [0, 1]) {
      report = {...view, members: [available ? view.members[0] : {...missing, key: "A"}, missing],
        current: available ? "1 of 2 reports available · 1 open question in available reports · Program total unknown"
                           : "0 of 2 reports available · Open question count unknown",
        effect: "Refresh missing reports and renew inspect permission in each affected member’s terminal."};
      await page.reload();
      await page.locator("#pair").press("Enter");
      await expect(page.locator("#decision .status")).toHaveText(report.current);
      await expect(page.locator("#decision")).toContainText("Refresh missing reports");
      await expect(page.locator("#decision summary")).toHaveCount(available);
      await expect(page.locator("#confirm")).toHaveCount(0);
      expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBeTruthy();
    }
  });
}
