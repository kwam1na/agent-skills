// The hosted program hub's page: reads the hub through the program store, hands each cut to the hub's own page script
// (program.js) in the blocks the local page embeds, and says the hosting status above it.
import { createProgramStore, type ProgramCut } from "./program-store";

// Loaded outside a page (a test importing `blocks`), it draws nothing.
const paged = typeof location !== "undefined" && typeof document !== "undefined";
const match = paged ? /^\/p\/([a-f0-9]{64})$/.exec(location.pathname) : null;
const statusNode = paged ? document.getElementById("hosting-status") : null;
const app = paged ? document.getElementById("app") : null;
const entry = paged ? document.querySelector<HTMLScriptElement>("script[data-renderer]") : null;

/** A cut as the local page's blocks hold it: each line's kind as where it was found, and its hosted page as its link. */
export function blocks(cut: ProgramCut) {
  const doc = { schemaVersion: "delivery-program/1", updated: cut.program.updated,
    program: { ...cut.program, plan: "" }, warnings: cut.warnings,
    lines: cut.lines.map(({ source, href, stories, ...line }) => ({ ...line, found: { source } })) };
  const lines = Object.fromEntries(cut.lines.map((line) => [String(line.row),
    { stories: line.stories, live: line.href, opens: line.href ? "hosted" : null }]));
  return { doc, lines, view: { title: cut.program.name, themeKey: "hosted-program:theme" } };
}
function seed(id: string, value: unknown) {
  document.getElementById(id)?.remove();
  const node = document.createElement("script");
  node.type = "application/json";
  node.id = id;
  node.textContent = JSON.stringify(value);
  document.body.appendChild(node);
}

if (match && statusNode && app && entry) {
  const store = createProgramStore(match[1]);
  const listeners: ((doc: unknown, lines: unknown) => void)[] = [];
  let started = false;
  store.onStatus((value) => {
    statusNode.textContent = value.detail;
    statusNode.setAttribute("data-hosting", value.kind);
    statusNode.hidden = value.kind === "current";
  });
  store.subscribe((cut) => {
    const { doc, lines, view } = blocks(cut);
    if (started) { for (const listener of listeners) listener(doc, lines); return; }
    started = true;
    seed("delivery-program", doc);
    seed("program-lines", lines);
    seed("delivery-view", view);
    app.removeAttribute("aria-busy");
    app.replaceChildren();
    // The hub's own script redraws from each later cut through this, rather than reading its address again.
    (globalThis as Record<string, unknown>).deliveryProgramHosted = { subscribe: (fn: (doc: unknown, lines: unknown) => void) => listeners.push(fn) };
    const script = document.createElement("script");
    script.src = entry.dataset.renderer!;
    document.body.appendChild(script);
  });
  store.start();
}
