// The hosted hub's status, the clock injected: a hub whose watcher stopped confirming reads as stale with when it was
// last heard, one still confirming never does, and a Complete hub reads as retained, never stale.
import { describe, it, expect } from 'vitest';
import { webcrypto } from 'node:crypto';
import programFixture from '../../../tests/fixtures/delivery-views/hosted/program/valid-releasing.json';
import olderFixture from '../../../tests/fixtures/delivery-views/hosted/program/valid-cross-repository.json';
import { attentionOf, createProgramStore, heardWords, type ProgramCut } from '../src/program-store';
import { API_VERSION, PROGRAM_RENDERER, STALE_MS } from '../src/protocol';

type Loose = Record<string, any>;
const PUBLIC = 'e'.repeat(64);
const HEARD = Date.parse('2026-12-03T12:00:00Z');
async function hex(text: string) {
  const hash = new Uint8Array(await webcrypto.subtle.digest('SHA-256', new TextEncoder().encode(text)));
  return Array.from(hash, (b) => b.toString(16).padStart(2, '0')).join('');
}
/** A viewer answering /p/<id>: the cut, and a receipt whose confirmation and server clock the test sets. */
async function viewer(cut: Loose, receipt: Partial<Loose> = {}) {
  const text = JSON.stringify(cut);
  const state = { text, digest: await hex(text), receipt };
  const fetcher = (async (path: string) => {
    const meta = { protocolVersion: API_VERSION, rendererVersion: PROGRAM_RENDERER, epoch: 1, sequence: 1, publishedAt: HEARD,
      sourceConfirmedAt: HEARD, serverNow: HEARD, stale: false, staleAfterMs: STALE_MS, digest: state.digest,
      sourceFingerprint: cut.sourceFingerprint, ...state.receipt };
    if (path === `/p/${PUBLIC}/current`) return new Response(JSON.stringify(meta));
    if (path === `/p/${PUBLIC}/snapshots/${state.digest}`) return new Response(state.text);
    return new Response('{}', { status: 404 });
  }) as typeof fetch;
  return { fetcher, state };
}
const cut = (state = 'Releasing') => { const value = structuredClone(programFixture) as Loose; value.program.state = state; return value; };

describe('hosted program store', () => {
  it('reads current while confirmed, then stale with when the hub was last heard once STALE_MS passes', async () => {
    let clock = 0;
    const { fetcher, state } = await viewer(cut());
    const store = createProgramStore(PUBLIC, { fetcher, now: () => clock });
    await store.load();
    expect(store.status()).toEqual({ kind: 'current', detail: 'Progress confirmed', lastHeard: HEARD });
    clock = STALE_MS - 1;
    expect(store.status().kind).toBe('current');
    clock = STALE_MS;
    expect(store.status()).toEqual({ kind: 'stale', lastHeard: HEARD, detail: 'Progress is stale · nothing from the hub since 3 Dec 12:00 UTC' });
    // A live watcher confirms on every pass: the next read carries a fresh confirmation, and the note clears.
    state.receipt = { sourceConfirmedAt: HEARD + STALE_MS, serverNow: HEARD + STALE_MS };
    await store.load();
    expect(store.status().kind).toBe('current');
    // The viewer's own word that it is stale counts at once.
    state.receipt = { stale: true };
    await store.load();
    expect(store.status().kind).toBe('stale');
  });
  it('reads a Complete hub as retained, never stale, however long ago it was last heard', async () => {
    let clock = 0;
    const { fetcher } = await viewer(cut('Complete'), { stale: true, serverNow: HEARD + 10 * STALE_MS });
    const store = createProgramStore(PUBLIC, { fetcher, now: () => clock });
    await store.load();
    clock = 100 * STALE_MS;
    expect(store.status()).toEqual({ kind: 'retained', lastHeard: HEARD, detail: 'Completed program · saved and retained' });
  });
  it('refuses a cut that fails its digest, its contract or its fingerprint, and a receipt of another kind', async () => {
    const broken = await viewer(cut());
    broken.state.text = broken.state.text.replace('Admin data layer', 'Admin data layeR');
    const store = createProgramStore(PUBLIC, { fetcher: broken.fetcher, now: () => 0 });
    await store.load();
    expect([store.status().kind, store.held()]).toEqual(['incompatible', null]);
    const invalid = cut(); invalid.lines[0].href = 'http://127.0.0.1:8123/';
    const refused = await viewer(invalid);
    const second = createProgramStore(PUBLIC, { fetcher: refused.fetcher, now: () => 0 });
    await second.load();
    expect(second.status().kind).toBe('incompatible');
    const other = await viewer(cut(), { rendererVersion: 'delivery-line-map/3' });
    const third = createProgramStore(PUBLIC, { fetcher: other.fetcher, now: () => 0 });
    await third.load();
    expect(third.status().kind).toBe('incompatible');
    const foreign = await viewer(cut(), { sourceFingerprint: 'f'.repeat(64) });
    const fourth = createProgramStore(PUBLIC, { fetcher: foreign.fetcher, now: () => 0 });
    await fourth.load();
    expect(fourth.status().kind).toBe('incompatible');
  });
  it('holds the new cut with its marks and attention list, and an older one with none, drawn with an empty list', async () => {
    const current = cut('Underway');
    current.lines[0].state = 'Waiting';
    current.lines[0].marks = [{ kind: 'listener' }, { kind: 'stale', since: '2026-12-03T10:00:00Z' }];
    current.lines[0].waitingOn = ['Finance'];
    current.program.attention = {
      needs: [{ rows: [2], text: 'Merge its ship pull request', kind: 'shipPullRequest', since: null }],
      waiting: [{ party: 'Finance', rows: [1], since: '2026-12-03T09:00:00Z' }] };
    const older = structuredClone(olderFixture) as Loose;
    expect(older.program.attention).toBeUndefined();
    expect(older.lines.some((line: Loose) => line.state === 'Running')).toBe(true);
    for (const [value, attention] of [[current, current.program.attention], [older, { needs: [], waiting: [] }]]) {
      const { fetcher } = await viewer(value);
      const store = createProgramStore(PUBLIC, { fetcher, now: () => 0 });
      await store.load();
      expect(store.status().kind).toBe('current');
      expect(store.held()).toEqual(value);
      expect(attentionOf(store.held() as ProgramCut)).toEqual(attention);
    }
    // A mark the contract doesn't know, or a party row naming no line, is refused.
    for (const change of [(value: Loose) => { value.lines[0].marks = [{ kind: 'late' }]; },
      (value: Loose) => { value.program.attention.waiting[0].rows = []; }]) {
      const value = structuredClone(current); change(value);
      const { fetcher } = await viewer(value);
      const store = createProgramStore(PUBLIC, { fetcher, now: () => 0 });
      await store.load();
      expect([store.status().kind, store.held()]).toEqual(['incompatible', null]);
    }
  });
  it('says the last-heard time as day, month and UTC time', () => {
    expect(heardWords(Date.parse('2026-01-05T07:04:00Z'))).toBe('5 Jan 07:04 UTC');
  });
});

describe('hosted program page blocks', () => {
  it('hands program.js the blocks the local page embeds: each line found as its kind, its hosted page as its link', async () => {
    const { blocks } = await import('../src/program-viewer');
    const value = cut() as Loose;
    const runs = [{ story: 'PH-1-1', kind: 'check', total: 5, done: 3, failed: 1, check: 'tests.test_pay' }];
    value.lines[0].runs = runs;
    const { doc, lines, view } = blocks(value as never) as Loose;
    // A line's lane runs go with its block, not the document, and a line with none has no such field.
    expect(lines['1'].runs).toEqual(runs);
    expect([doc.lines.some((line: Loose) => 'runs' in line), Object.entries(lines).filter(([, line]) => 'runs' in (line as Loose)).length]).toEqual([false, 1]);
    expect(doc.schemaVersion).toBe('delivery-program/1');
    expect(doc.program.name).toBe('Admin data layer');
    expect(doc.lines.map((line: Loose) => [line.row, line.found, 'href' in line, 'stories' in line, 'source' in line]))
      .toEqual(value.lines.map((line: Loose) => [line.row, { source: line.source }, false, false, false]));
    expect(Object.fromEntries(Object.entries(lines).map(([row, line]) => [row, [(line as Loose).live, (line as Loose).opens]])))
      .toEqual(Object.fromEntries(value.lines.map((line: Loose) => [String(line.row), [line.href, line.href ? 'hosted' : null]])));
    expect(lines['1'].stories).toEqual(value.lines[0].stories);
    // The machine goes with neither: a block of its own, null when the cut has none.
    const machine = { capacity: 10, used: 0, running: [], waiting: [{ slots: 2 }] };
    expect([(blocks(value as never) as Loose).machine, (blocks({ ...value, machine } as never) as Loose).machine]).toEqual([null, machine]);
    expect(view).toEqual({ title: 'Admin data layer', themeKey: 'hosted-program:theme' });
  });
});
