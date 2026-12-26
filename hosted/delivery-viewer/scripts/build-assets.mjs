import { readFile, writeFile } from "node:fs/promises";
import { createHash } from "node:crypto";
import { build } from "esbuild";
import { gunzipSync } from "node:zlib";
import { buildFonts } from "./fonts.mjs";
const root = new URL("../../../", import.meta.url);
const corpus = (name) =>
  readFile(new URL(`skills/delivery-views/assets/${name}`, root), "utf8");
let line = await corpus("line-map.js");
function patch(before, after) {
  if (line.split(before).length !== 2) throw Error("hosted.asset_hook_drift");
  line = line.replace(before, after);
}
// Small host adapter; every chapter/detail renderer still comes from the corpus. The hosted snapshot is the local live
// view's own cut, so the page draws everything the local page does: these hooks only replace the local page's HTML
// refresh with the hosted store's coherent projection push, and hand the hero's live line to the host.
// The hero's live line goes to the host as it is drawn, so the hosting status sits in it rather than in a strip above
// the page; the renderer's own focus marks then carry keyboard focus across redraws.
patch(
  "since(doc, meta, closed)));",
  "hostedLine(since(doc, meta, closed))));",
);
patch(
  "  function runFor(doc, item) {",
  'function hostedLine(node) { var hook = globalThis.deliveryHostedLine; if (typeof hook === "function") { try { hook(node); } catch (error) { /* the line stands as drawn */ } } return node; }\n  function runFor(doc, item) {',
);
patch(
  "  function refreshRuns(wait) {",
  '  function refreshRuns(wait) { if (globalThis.deliveryStateStore && typeof globalThis.deliveryStateStore.projection === "function") { return; }',
);
patch(
  "  function servedLive() {",
  '  function servedLive() { if (globalThis.deliveryStateStore && typeof globalThis.deliveryStateStore.projection === "function") { return false; }',
);
patch(
  "        store.subscribe(function (doc) {",
  '        store.subscribe(function (doc) {\n          if (typeof store.projection === "function") { receiveHosted(store.projection()); }',
);
patch(
  '  safely(embedded, "first");\n  var store = globalThis.deliveryStateStore;',
  `  function receiveHosted(payload) {
    if (!payload) { return; }
    VIEW = payload.view; runs = payload.runs; nativeReviews = payload.reviews; readLinks(payload.links);
    PLAN = payload.plan || null; plan = PLAN && isObject(PLAN.plan) ? PLAN.plan : null; NEEDS = payload.needs || null;
    FILES = payload.files ? readNeeds(JSON.stringify(payload.files)) : null;
    LEFT_OPEN = payload.leftOpen ? readNeeds(JSON.stringify(payload.leftOpen)) : null;
    LANE_RUNS = payload.laneRuns ? readNeeds(JSON.stringify(payload.laneRuns)) : null;
    MACHINE = payload.machine ? readNeeds(JSON.stringify(payload.machine)) : null;
    // A plan first published mid-visit gets its chapter as every chapter is made: watched, and arriving like the others.
    if (PLAN) { chapter("plan"); }
    if (parts.plan) { parts.plan.parentElement.hidden = !PLAN; rail.querySelector('[href="#plan"]').hidden = !PLAN; }
  }
  safely(embedded, "first");
  var store = globalThis.deliveryStateStore;`,
);
// A pushed projection keeps the reader's place through the page's own redraw transaction (page.redraw in page.js),
// with its subject, folds, focus and line scroll: the host keeps no page state of its own.
const renderer = (
  await build({
    stdin: {
      // The page controller first, as every local page loads it, so the run summary, the machine and the line map find `page`.
      contents: (await corpus("page.js")) + "\n" + (await corpus("run-summary.js")) + "\n" + (await corpus("machine.js")) + "\n" + line,
      resolveDir: new URL("../", import.meta.url).pathname,
    },
    bundle: true,
    format: "iife",
    platform: "browser",
    target: "es2022",
    write: false,
  })
).outputFiles[0].text;
const viewer = (
  await build({
    entryPoints: [new URL("../src/viewer.ts", import.meta.url).pathname],
    bundle: true,
    format: "iife",
    platform: "browser",
    target: "es2022",
    write: false,
  })
).outputFiles[0].text;
// The program hub's page: the page controller, the machine's drawing and the hub's own script, as the local hub loads them, and its viewer.
const programRenderer = (
  await build({
    stdin: { contents: (await corpus("page.js")) + "\n" + (await corpus("machine.js")) + "\n" + (await corpus("program.js")), resolveDir: new URL("../", import.meta.url).pathname },
    bundle: true, format: "iife", platform: "browser", target: "es2022", write: false,
  })
).outputFiles[0].text;
const programViewer = (
  await build({
    entryPoints: [new URL("../src/program-viewer.ts", import.meta.url).pathname],
    bundle: true, format: "iife", platform: "browser", target: "es2022", write: false,
  })
).outputFiles[0].text;
const assets = {};
// Text is kept as it is; bytes (fonts) are kept as base64 and decoded once by the worker.
function asset(body, extension, type) {
  const hash = createHash("sha256").update(body).digest("hex");
  const path = `/assets/${hash}.${extension}`;
  assets[path] =
    typeof body === "string"
      ? { body, type }
      : { body: Buffer.from(body).toString("base64"), type, encoding: "base64" };
  return path;
}
const source = await readFile(
  new URL("skills/delivery-views/scripts/render.py", root),
  "utf8",
);
const pageCss =
  (await corpus("line-map.css")) +
  "\n" +
  (await corpus("run-summary.css")) +
  "\n" +
  (await readFile(new URL("../src/viewer.css", import.meta.url), "utf8"));
// The local view loads its fonts from this link; the hosted page serves the same faces from its own origin.
const fontsUrl = JSON.parse(source.match(/^FONTS = ("[^"]*")$/m)?.[1] ?? "null");
if (typeof fontsUrl !== "string") throw Error("hosted.font_url_drift: render.py no longer sets FONTS");
const fonts = await buildFonts({
  fontsDir: new URL("../fonts/", import.meta.url),
  fontsUrl,
  stylesheet: pageCss,
  asset,
});
const css = fonts + pageCss;
const rendererPath = asset(renderer, "js", "text/javascript; charset=utf-8");
const viewerPath = asset(viewer, "js", "text/javascript; charset=utf-8");
const cssPath = asset(css, "css", "text/css; charset=utf-8");
const programCss = fonts + (await corpus("line-map.css")) + "\n" + (await corpus("program.css")) + "\n" +
  (await readFile(new URL("../src/viewer.css", import.meta.url), "utf8"));
const programRendererPath = asset(programRenderer, "js", "text/javascript; charset=utf-8");
const programViewerPath = asset(programViewer, "js", "text/javascript; charset=utf-8");
const programCssPath = asset(programCss, "css", "text/css; charset=utf-8");
// Prerenders a same-origin hub or delivery link once the reader points at it (about 200ms) or presses it. A current
// shell's response names this file in its Speculation-Rules header, so the shell and its content security policy are
// unchanged. A path pattern matches only on the page's own origin, so external links are never prerendered.
const speculationRules = asset(
  JSON.stringify({ prerender: [{ source: "document", where: { or: [{ href_matches: "/d/*" }, { href_matches: "/p/*" }] }, eagerness: "moderate" }] }),
  "json",
  "application/speculationrules+json",
);
const theme = JSON.parse(
  source.match(/^THEME_SWITCH = \((".*")\)$/m)?.[1] ?? "null",
);
if (typeof theme !== "string") throw Error("hosted.theme_hook_drift");
// While a page waits for its cut it shows a skeleton of its own shape and, only after 300ms, a thin pending bar; never
// words. The words stay in the status node for assistive technology. The viewer is render-blocking: a cold first move
// onto a page whose viewer arrives after its first render is refused its view transition by Chromium.
const bar = '<div class="hosted-pending" aria-hidden="true"></div>';
const bones = (count, name) => `<span class="bone ${name}"></span>`.repeat(count);
const deliverySkeleton = `<div class="hosted-skeleton delivery-skeleton" aria-hidden="true"><div class="skeleton-now">${bones(1, "bone-kicker")}${bones(2, "bone-title")}${bones(1, "bone-say")}</div><div class="skeleton-lines">${bones(4, "bone-line")}</div><div class="skeleton-rail">${"<i></i>".repeat(5)}</div></div>`;
const hubSkeleton = `<div class="hosted-skeleton hub-skeleton" aria-hidden="true">${bones(1, "bone-title")}<div class="skeleton-map">${bones(4, "bone-track")}</div><div class="program-skeleton">${bones(3, "bone-strip")}</div></div>`;
const shell = `<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><meta name="color-scheme" content="light dark"><meta name="referrer" content="no-referrer"><meta name="robots" content="noindex,nofollow,noarchive"><title>Hosted delivery</title><link rel="stylesheet" href="${cssPath}"><script defer blocking="render" src="${viewerPath}" data-renderer="${rendererPath}"></script></head><body>${bar}<a href="#app" class="hosted-skip">Skip to delivery</a>${theme}<p id="hosting-status" class="hosting-status hosted-announce" role="status" aria-live="polite">Loading hosted progress…</p><main id="app" tabindex="-1" aria-busy="true">${deliverySkeleton}</main><noscript>This read-only delivery view requires JavaScript.</noscript></body></html>`;
const programShell = `<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><meta name="color-scheme" content="light dark"><meta name="referrer" content="no-referrer"><meta name="robots" content="noindex,nofollow,noarchive"><title>Hosted program</title><link rel="stylesheet" href="${programCssPath}"><script defer blocking="render" src="${programViewerPath}" data-renderer="${programRendererPath}"></script></head><body>${bar}<a href="#app" class="hosted-skip">Skip to the program</a>${theme}<p id="hosting-status" class="hosting-status hosted-announce" role="status" aria-live="polite">Loading the hosted hub…</p><main id="app" class="program" tabindex="-1" aria-busy="true">${hubSkeleton}</main><noscript>This read-only program view requires JavaScript.</noscript></body></html>`;
// Preserve assets referenced by old HTML or in-flight requests during a deployment.
const retained = JSON.parse(await readFile(new URL("../renderers/index.json", import.meta.url), "utf8"));
const shells = {};
for (const [version, { archive, sha256 }] of Object.entries(retained)) {
  const bytes = await readFile(new URL(`../renderers/${archive}`, import.meta.url));
  if (createHash("sha256").update(bytes).digest("hex") !== sha256) {
    throw Error(`Retained renderer archive failed its digest check: ${version}`);
  }
  const bundle = JSON.parse(gunzipSync(bytes).toString("utf8"));
  for (const [path, asset] of Object.entries(bundle.assets)) {
    if (Object.hasOwn(assets, path) && JSON.stringify(assets[path]) !== JSON.stringify(asset)) {
      throw Error(`Conflicting immutable asset in ${version}: ${path}`);
    }
    assets[path] = asset;
  }
  shells[version] = bundle.shell;
}
await writeFile(
  new URL("../src/generated-assets.ts", import.meta.url),
  `// Generated from trusted corpus assets; do not edit.\nexport const assets: Record<string,{body:string;type:string;encoding?:"base64"}> = ${JSON.stringify(assets)};\nexport const shell = ${JSON.stringify(shell)};\nexport const programShell = ${JSON.stringify(programShell)};\nexport const retainedShells: Record<string,string> = ${JSON.stringify(shells)};\n// The renderer each current shell adds once it holds a cut, which its response asks the browser to preload.\nexport const shellRenderer = ${JSON.stringify(rendererPath)};\nexport const programShellRenderer = ${JSON.stringify(programRendererPath)};\n// The rules a current shell's response names in its Speculation-Rules header.\nexport const speculationRules = ${JSON.stringify(speculationRules)};\n`,
);
await writeFile(
  new URL("../test/assets.generated.json", import.meta.url),
  JSON.stringify(
    {
      renderer,
      viewer,
      css,
      shell,
      programShell,
      programRenderer,
      programViewer,
      paths: { rendererPath, viewerPath, cssPath, programRendererPath, programViewerPath, programCssPath },
      fonts: Object.entries(assets)
        .filter(([, value]) => value.type === "font/woff2")
        .map(([path]) => path),
    },
    null,
    2,
  ) + "\n",
);
