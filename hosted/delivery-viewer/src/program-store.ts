// A program hub's hosted page, read: its current cut from /p/<publicId>, checked against its digest, its contract
// and its fingerprint, and the page's status from the receipt. A hub its watcher stopped confirming reads as stale,
// with when it was last heard; a Complete hub is terminal and reads as retained, never stale.
import { API_VERSION, ID, PROGRAM_RENDERER, STALE_MS, parse, programProjection } from "./protocol";

/** A line's health mark: the lead isn't listening, the hub's copy is behind, the line has gone quiet, its hosted page
 * has fallen behind, on a plan-side line the member hasn't been seen yet (`unfound`, with why), or no Epics row names
 * the line, drawn from a delivery that claims the program (`unlisted`, with why). */
export interface ProgramMark {
  kind: "listener" | "stale" | "quiet" | "page" | "unfound" | "unlisted";
  since?: string;
  why?: string;
}
export interface ProgramLine {
  row: number;
  key: string | null;
  title: string;
  source: string;
  /** Its one state. A cut an older watcher published may say Running, and carry flags beside it. */
  state: string;
  marks?: ProgramMark[];
  /** False on a line no Epics row names, drawn after the table's lines; absent otherwise. */
  listed?: false;
  flags?: string[];
  /** On a closed line that doesn't read On main, the parties its standing release waits name. */
  waitingOn?: string[] | null;
  /** A closed line's follow-up, as the follow-up's own record says; absent otherwise. */
  followUp?: ProgramFollowUp;
  href: string | null;
  stories: unknown[];
  /** The line's lane runs going now; absent when none goes. */
  runs?: unknown[];
  [field: string]: unknown;
}
/** A closed member's follow-up: its key, how many of its pull requests merged of how many, and its state. */
export interface ProgramFollowUp {
  key: string;
  merged: number;
  total: number;
  state: "waiting" | "merged" | "stopped";
}
/** The program's membership as its build reconciled the Epics table with the deliveries that claim it. */
export interface ProgramMembership {
  complete: boolean;
  listed: number;
  unlisted: number;
  unfound: number;
  stale: number;
  problems: { key?: string; plan?: string; cause: string }[];
  oldest: string | null;
}
/** Whether the program's integration base is ready for release, as its last check found it: ready with nothing failing,
 * failing with what failed (a conflicting file, a build and its error's last line, or the full suite and its last
 * line), stale when the check is older than either remote head, unchecked before any check ran (every field null or
 * empty). `resolved` names the plan files the check resolved to their home's side. */
export interface ProgramReady {
  state: "ready" | "failing" | "stale" | "unchecked";
  base: string | null;
  default: string | null;
  behind: number | null;
  at: string | null;
  items: { kind: "conflict" | "build" | "suite"; name: string; why: string | null }[];
  resolved: string[];
}
/** What needs the operator: their decisions in line order, then one row per named party, longest wait first. */
export interface ProgramAttention {
  /** `entry`: the journal entry a need came from in its member's record, when it names one. */
  needs: { rows: number[]; text: string; kind: string | null; since: string | null; entry?: number }[];
  waiting: { party: string; rows: number[]; since: string | null }[];
}
export interface ProgramCut {
  schemaVersion: "hosted-program-snapshot/1";
  sourceFingerprint: string;
  program: { name: string; folder: string; default: string; state: string; headline: string; note: string | null; updated: string;
    /** [closed lines, lines], and the attention list: absent from a cut an older watcher published. */
    closed?: [number, number]; attention?: ProgramAttention;
    /** Absent from a cut an older watcher published. */
    membership?: ProgramMembership;
    /** Absent from a cut an older watcher published. */
    ready?: ProgramReady };
  lines: ProgramLine[];
  warnings: string[];
  /** The machine the lines' work runs on: absent when nothing runs or waits there, and from an older watcher's cut. */
  machine?: Record<string, unknown>;
}
/** A cut's attention list, empty for a cut an older watcher published without one. */
export function attentionOf(cut: ProgramCut): ProgramAttention {
  return cut.program.attention ?? { needs: [], waiting: [] };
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
const MAX_SNAPSHOT = 16 * 1024 * 1024;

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
  // Set by a cut the page was served with: the first read then waits its turn, since the receipt is new.
  let adopted = false;
  let reading: ReturnType<typeof setInterval> | null = null,
    ticking: ReturnType<typeof setInterval> | null = null;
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
        const bytes = await read(`/p/${publicId}/snapshots/${meta.digest}`, MAX_SNAPSHOT);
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
  /**
   * Takes the cut the page was served with, checked exactly as a fetched one: the receipt as /current's is, the
   * snapshot's UTF-8 bytes against its digest, then the hub's contract and fingerprint. True when it is now held and
   * its subscribers told; false, changing nothing, when anything fails or a cut is already held.
   */
  async function adopt(value: unknown, snapshot: unknown): Promise<boolean> {
    if (held || typeof snapshot !== "string") return false;
    const sampledAt = now();
    const meta = metadata(value);
    if (!meta) return false;
    let cut: ProgramCut;
    try {
      const bytes = new TextEncoder().encode(snapshot);
      if (bytes.length > MAX_SNAPSHOT || await sha256(bytes) !== meta.digest) return false;
      const parsed = parse(bytes);
      if (programProjection(parsed).sourceFingerprint !== meta.sourceFingerprint) return false;
      cut = parsed as ProgramCut;
    } catch {
      return false;
    }
    if (held) return false;
    held = cut;
    receipt = meta;
    receivedAt = sampledAt;
    problem = null;
    adopted = true;
    for (const listener of subscribers) listener(held);
    announce();
    return true;
  }
  return {
    adopt,
    load,
    status,
    held: () => held,
    subscribe(listener: (cut: ProgramCut) => void) { subscribers.add(listener); },
    onStatus(listener: (value: ProgramStatus) => void) { statuses.add(listener); },
    /** Reads the hub again every five seconds, and says its status every second, so staleness shows without a read. */
    start() {
      if (reading) return;
      if (!adopted) void load();
      adopted = false;
      reading = setInterval(() => void load(), 5000);
      ticking = setInterval(announce, 1000);
    },
    /** Stops reading and saying, while the page is hidden; start() reads again at once. */
    stop() {
      adopted = false;
      if (reading) clearInterval(reading);
      if (ticking) clearInterval(ticking);
      reading = ticking = null;
    },
  };
}
