// The hosted program hub's page: reads the hub through the program store, hands each cut to the hub's own page script
// (program.js) in the blocks the local page embeds, and says the hosting status above it.
import { createProgramStore, type ProgramCut } from "./program-store";
import { pendingBar } from "./pending";
import { runWhileShown } from "./shown";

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
    lines: cut.lines.map(({ source, href, stories, runs, ...line }) => ({ ...line, found: { source } })) };
  const lines = Object.fromEntries(cut.lines.map((line) => [String(line.row),
    { stories: line.stories, ...(line.runs ? { runs: line.runs } : {}), live: line.href, opens: line.href ? "hosted" : null }]));
  return { doc, lines, machine: cut.machine ?? null, view: { title: cut.program.name, themeKey: "hosted-program:theme" } };
}
function seed(id: string, value: unknown) {
  document.getElementById(id)?.remove();
  const node = document.createElement("script");
  node.type = "application/json";
  node.id = id;
  node.textContent = JSON.stringify(value);
  document.body.appendChild(node);
}

/** The cut block the page was served with, read once and taken off the page, or null when there is none to read. */
function servedCut(): { receipt: unknown; snapshot: unknown } | null {
  const block = document.getElementById("hosted-cut");
  if (!block) return null;
  block.remove();
  try {
    const value = JSON.parse(block.textContent ?? "");
    return value && typeof value === "object" && !Array.isArray(value) ? { receipt: value.receipt, snapshot: value.snapshot } : null;
  } catch {
    return null;
  }
}

if (match && statusNode && app && entry) {
  const store = createProgramStore(match[1]);
  const listeners: ((doc: unknown, lines: unknown, machine: unknown) => void)[] = [];
  let started = false;
  const endPending = pendingBar(document.querySelector<HTMLElement>(".hosted-pending"));
  store.onStatus((value) => {
    // With nothing to draw, a hub that can't get its cut stops waiting, and its words, seen, say why. Otherwise they are
    // there for assistive technology only.
    const stuck = !store.held() && (value.kind === "unavailable" || value.kind === "incompatible");
    if (stuck) endPending();
    statusNode.classList.toggle("hosted-announce", !stuck);
    statusNode.textContent = value.detail;
    statusNode.setAttribute("data-hosting", value.kind);
    statusNode.hidden = value.kind === "current";
  });
  store.subscribe((cut) => {
    const { doc, lines, machine, view } = blocks(cut);
    if (started) { for (const listener of listeners) listener(doc, lines, machine); return; }
    started = true;
    seed("delivery-program", doc);
    seed("program-lines", lines);
    if (machine) seed("delivery-machine", machine);
    seed("delivery-view", view);
    app.removeAttribute("aria-busy");
    // The skeleton stays until the hub's own script draws over it.
    // The hub's own script redraws from each later cut through this, rather than reading its address again.
    (globalThis as Record<string, unknown>).deliveryProgramHosted = { confirmedAt: () => store.status().lastHeard, subscribe: (fn: (doc: unknown, lines: unknown, machine: unknown) => void) => listeners.push(fn) };
    const script = document.createElement("script");
    script.src = entry.dataset.renderer!;
    script.addEventListener("load", endPending);
    script.addEventListener("error", () => {
      endPending();
      app.textContent = "Hub assets unavailable. Reload this page to retry.";
    });
    document.body.appendChild(script);
  });
  // The page was served with its current cut: drawn from it at once, with no request. Without one, or with one that
  // fails a check, the store reads the cut as it always has.
  // The store starts once that is settled, and stops and starts with the page, as the delivery's does: a prerendered
  // hub, drawn from its cut, reads nothing until it is shown.
  const served = servedCut();
  const settled = runWhileShown(store);
  void (served ? store.adopt(served.receipt, served.snapshot) : Promise.resolve(false)).then(settled);
}
