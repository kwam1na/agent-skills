// What renders a page without opening it: the shipped renderer's path and a child-process runner. Nothing here needs
// jsdom, so the hosted viewer's browser tests, which install only the viewer's own packages, can render a page too.
import { spawnSync } from "node:child_process";
import { closeSync, mkdtempSync, openSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";

export const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..", "..");
export const RENDER = path.join(ROOT, "skills", "delivery-views", "scripts", "render.py");

/**
 * spawnSync, with any `input` given to the child as a file it reads for stdin rather than through a pipe: on macOS a
 * pipe that `input` writes into can leave the child waiting on stdin for an end that never comes, and the page lane
 * then runs out its whole limit. A child that still runs past `timeout` is stopped, so the row fails and says so.
 */
export function runSync(command, args, { input, timeout = 120000, ...options } = {}) {
  if (input === undefined) return spawnSync(command, args, { timeout, ...options });
  const folder = mkdtempSync(path.join(tmpdir(), "page-input-"));
  const file = path.join(folder, "stdin");
  writeFileSync(file, input);
  const fd = openSync(file, "r");
  try {
    return spawnSync(command, args, { timeout, ...options, stdio: [fd, "pipe", "pipe"] });
  } finally {
    closeSync(fd);
    rmSync(folder, { recursive: true, force: true });
  }
}
