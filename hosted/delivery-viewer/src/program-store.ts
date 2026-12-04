// A program hub's hosted page, read: its current cut from /p/<publicId>, checked against its digest, its contract
// and its fingerprint, and the page's status from the receipt. A hub its watcher stopped confirming reads as stale,
// with when it was last heard; a Complete hub is terminal and reads as retained, never stale.
import { API_VERSION, ID, PROGRAM_RENDERER, STALE_MS, programProjection } from "./protocol";

export interface ProgramLine {
  row: number;
  key: string | null;
  title: string;
  source: string;
  state: string;
  flags: string[];
  href: string | null;
  stories: unknown[];
  [field: string]: unknown;
}
export interface ProgramCut {
  schemaVersion: "hosted-program-snapshot/1";
  sourceFingerprint: string;
  program: { name: string; folder: string; default: string; state: string; headline: string; note: string | null; updated: string };
  lines: ProgramLine[];
  warnings: string[];
}
interface Metadata {
  digest: string;
  sourceFingerprint: string;
  epoch: number;
  sequence: number;
  publishedAt: number;
  sourceConfirmedAt: number;
  serverNow: number;
  stale: boolean;
}
export interface ProgramStatus {
  kind: "loading" | "current" | "stale" | "retained" | "unavailable" | "incompatible";
  detail: string;
  lastHeard: number | null;
}
export interface ProgramStoreOptions {
  fetcher?: typeof fetch;
  /** A monotonic clock in milliseconds, for the time since the receipt was read. */
  now?: () => number;
}
const MAX_CURRENT = 4096;

async function sha256(bytes: Uint8Array<ArrayBuffer>): Promise<string> {
  const hash = new Uint8Array(await crypto.subtle.digest("SHA-256", bytes));
  return Array.from(hash, (byte) => byte.toString(16).padStart(2, "0")).join("");
}
function metadata(value: unknown): Metadata | null {
  if (!value || typeof value !== "object") return null;
  const row = value as Record<string, unknown>;
  const whole = (name: string) => Number.isSafeInteger(row[name]) && (row[name] as number) >= 0;
  if (row.protocolVersion !== API_VERSION || row.rendererVersion !== PROGRAM_RENDERER || row.staleAfterMs !== STALE_MS
    || typeof row.stale !== "boolean" || !["epoch", "sequence", "publishedAt", "sourceConfirmedAt", "serverNow"].every(whole)
    || typeof row.digest !== "string" || !ID.test(row.digest) || typeof row.sourceFingerprint !== "string"
    || !ID.test(row.sourceFingerprint)) return null;
  return row as unknown as Metadata;
}
/** When the hub was last heard from, as the stale note says it: day, month, time, UTC. */
export function heardWords(at: number): string {
  const date = new Date(at);
  const months = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
  const two = (n: number) => String(n).padStart(2, "0");
  return `${date.getUTCDate()} ${months[date.getUTCMonth()]} ${two(date.getUTCHours())}:${two(date.getUTCMinutes())} UTC`;
}

export function createProgramStore(publicId: string, options: ProgramStoreOptions = {}) {
  if (!ID.test(publicId)) throw new Error("unavailable");
  const fetcher = options.fetcher ?? fetch.bind(globalThis);
  const now = options.now ?? (() => performance.now());
  let held: ProgramCut | null = null;
  let receipt: Metadata | null = null;
  let receivedAt = 0;
  let problem: "unavailable" | "incompatible" | null = null;
  const subscribers = new Set<(cut: ProgramCut) => void>();
  const statuses = new Set<(value: ProgramStatus) => void>();

  function status(): ProgramStatus {
    const lastHeard = receipt ? receipt.sourceConfirmedAt : null;
    if (!held || !receipt) {
      const kind = problem ?? "loading";
      return { kind, lastHeard, detail: { loading: "Loading the hosted hub…", unavailable: "Hosted hub unavailable",
        incompatible: "This hosted view requires a compatible hub" }[kind] };
    }
    // A Complete hub's cut is its last: its watcher stopped by design, so it is retained, never stale.
    if (held.program.state === "Complete")
      return { kind: "retained", lastHeard, detail: problem ? "Saved completed program · connection unavailable"
        : "Completed program · saved and retained" };
    const expired = receipt.stale || receipt.serverNow - receipt.sourceConfirmedAt + Math.max(0, now() - receivedAt) >= STALE_MS;
    if (expired) return { kind: "stale", lastHeard,
      detail: `Progress is stale · nothing from the hub since ${heardWords(receipt.sourceConfirmedAt)}` };
    if (problem) return { kind: problem, lastHeard, detail: problem === "unavailable" ? "Update unavailable · showing the last saved hub"
      : "Incompatible update · showing the last saved hub" };
    return { kind: "current", lastHeard, detail: "Progress confirmed" };
  }
  function announce() {
    const value = status();
    for (const listener of statuses) listener(value);
  }
  async function read(path: string, limit: number): Promise<Uint8Array<ArrayBuffer>> {
    const answer = await fetcher(path, { cache: "no-store", credentials: "omit", redirect: "error" });
    if (!answer.ok) throw new Error("unavailable");
    const bytes = new Uint8Array(await answer.arrayBuffer());
    if (bytes.length > limit) throw new Error("unavailable");
    return bytes;
  }
  async function load(): Promise<void> {
    try {
      const meta = metadata(JSON.parse(new TextDecoder().decode(await read(`/p/${publicId}/current`, MAX_CURRENT))));
      if (!meta) { problem = "incompatible"; return announce(); }
      if (!held || !receipt || meta.digest !== receipt.digest) {
        const bytes = await read(`/p/${publicId}/snapshots/${meta.digest}`, 16 * 1024 * 1024);
        if (await sha256(bytes) !== meta.digest) { problem = "incompatible"; return announce(); }
        const value = JSON.parse(new TextDecoder().decode(bytes));
        try {
          if (programProjection(value).sourceFingerprint !== meta.sourceFingerprint) throw new Error("fingerprint");
        } catch { problem = "incompatible"; return announce(); }
        held = value as ProgramCut;
        for (const listener of subscribers) listener(held);
      }
      receipt = meta;
      receivedAt = now();
      problem = null;
    } catch {
      problem = "unavailable";
    }
    announce();
  }
  return {
    load,
    status,
    held: () => held,
    subscribe(listener: (cut: ProgramCut) => void) { subscribers.add(listener); },
    onStatus(listener: (value: ProgramStatus) => void) { statuses.add(listener); },
    /** Reads the hub again every five seconds, and says its status every second, so staleness shows without a read. */
    start() {
      void load();
      setInterval(() => void load(), 5000);
      setInterval(announce, 1000);
    },
  };
}
