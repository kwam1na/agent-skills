// The machine as the renderer embeds it: machine-block.json is what a real ledger gives, held to it by the renderer's own
// tests, and each case here changes that one.
import { headOf, item, journal, record } from "./plan-fixtures.mjs";
import { readFileSync } from "node:fs";

/** When the block was read: the ledger's clock in the fixture. */
export const READ_AT = "2027-01-15T08:00:00.000Z";
const BLOCK = readFileSync(new URL("./machine-block.json", import.meta.url), "utf8");
/** The full reading, with `change` made to it. */
export function machine(change = () => {}) {
  const block = JSON.parse(BLOCK);
  change(block);
  return block;
}
/** The ledger as a view shows it when another process holds its lock. */
export const BUSY = { name: "Olorin", unavailable: "another process holds its lock" };

/** A delivery with one story building, last written when the machine was read. */
export function delivery(entries = []) {
  const doc = record({ planned: [{ subject: "APP-21", title: "Take a card payment", lane: "lane-1", stage: "building" }], queue: [item("APP-15", "queued")],
    journal: journal([[0, "lane.assigned", "APP-21"], ...entries]), meta: { trackerParent: "APP-10", baseHead: headOf("base"), updatedAt: READ_AT } });
  return doc;
}
/** A drawn page with the machine's block as the renderer places it, beside the others. */
export function withMachine(page, block) {
  const text = JSON.stringify(block).replace(/</g, "\\u003c");
  return page.replace("<script>\n", () => `<script type="application/json" id="delivery-machine">${text}</script>\n<script>\n`);
}
