// A program hub's cuts at the ingestion boundary: its own renderer, its own contract, and its own routes, kept apart
// from a delivery's in both directions.
import { describe, it, expect } from 'vitest';
import programFixture from '../../../tests/fixtures/delivery-views/hosted/program/valid-releasing.json';
import olderFixture from '../../../tests/fixtures/delivery-views/hosted/program/valid-cross-repository.json';
import { id, session, request, route, upload, fixture, TOKEN } from './helpers';
import { PROGRAM_RENDERER, RENDERER, digest } from '../src/protocol';
import { programShell, programShellRenderer, shell, speculationRules } from '../src/generated-assets';
import { readPage } from '../../conformance/page.mjs';

type Loose = Record<string, any>;
const program = () => structuredClone(programFixture) as Loose;
async function send(publicId: string, body: unknown, renderer: string, sequence = 1) {
  const text = JSON.stringify(body);
  return request(route(publicId, 'snapshots'), { method: 'POST', body: text, headers: { 'X-Renderer-Version': renderer,
    'X-Writer-Epoch': '1', 'X-Snapshot-Sequence': String(sequence), 'X-Snapshot-Digest': await digest(new TextEncoder().encode(text)) } }, TOKEN);
}

describe('program hub ingestion', () => {
  it('takes a program cut under its own renderer and serves it at /p/ only', async () => {
    const publicId = id();
    expect((await session(publicId, { deliveryKey: 'program.admin' })).status).toBe(200);
    expect((await send(publicId, program(), PROGRAM_RENDERER)).status).toBe(200);
    const before = await (await request(`/p/${publicId}/current`, {}, null)).json() as Loose;
    const page = await request(`/p/${publicId}`, {}, null);
    expect(page.status).toBe(200);
    // The hub's page is its built shell with the current cut added: the receipt /current answers, stamped as it was
    // served, and the stored bytes. Its renderer is preloaded.
    const cut = readPage(await page.text());
    expect(cut.outside).toBe(programShell);
    const current = await (await request(`/p/${publicId}/current`, {}, null)).json() as Loose;
    expect({ ...cut.receipt, serverNow: 0 }).toEqual({ ...before, serverNow: 0 });
    expect(cut.receipt.serverNow).toBeGreaterThanOrEqual(before.serverNow);
    expect(cut.receipt.serverNow).toBeLessThanOrEqual(current.serverNow);
    expect(cut.snapshot).toBe(JSON.stringify(program()));
    expect(cut.outside).not.toContain(publicId);
    expect(cut.outside).not.toContain(program().program.name);
    expect(page.headers.get('Link')).toBe(`<${programShellRenderer}>; rel=preload; as=script`);
    expect(page.headers.get('Speculation-Rules')).toBe(`"${speculationRules}"`);
    expect(programShell).toContain(`data-renderer="${programShellRenderer}"`);
    expect([current.rendererVersion, current.stale, current.staleAfterMs]).toEqual([PROGRAM_RENDERER, false, 120000]);
    expect(JSON.parse(await (await request(`/p/${publicId}/snapshots/${current.digest}`, {}, null)).text())).toEqual(program());
    // Never as a delivery's page.
    for (const path of [`/d/${publicId}`, `/d/${publicId}/current`, `/d/${publicId}/snapshots/${current.digest}`])
      expect((await request(path, {}, null)).status).toBe(404);
  });
  it('takes the new cut, with one state per line, health marks and an attention list, and an older cut without them', async () => {
    const current = program();
    current.lines[0].state = 'Building';
    current.lines[0].marks = [{ kind: 'quiet', since: '2026-12-03T05:00:00Z' }];
    current.lines[0].waitingOn = ['Finance'];
    current.program.attention = { needs: [{ rows: [1], text: 'Answer the question', kind: 'question', since: null }],
      waiting: [{ party: 'Finance', rows: [1], since: '2026-12-03T09:00:00Z' }] };
    const older = structuredClone(olderFixture) as Loose;
    expect(older.program.closed).toBeUndefined();
    for (const body of [current, older]) {
      const publicId = id();
      await session(publicId, { deliveryKey: 'program.admin' });
      expect((await send(publicId, body, PROGRAM_RENDERER)).status).toBe(200);
      const answer = await request(`/p/${publicId}/current`, {}, null);
      const digestOf = ((await answer.json()) as Loose).digest;
      expect(JSON.parse(await (await request(`/p/${publicId}/snapshots/${digestOf}`, {}, null)).text())).toEqual(body);
    }
  });
  it('takes a closed line waiting on its release and naming its follow-up, and refuses either outside its contract', async () => {
    const current = program();
    Object.assign(current.lines[0], { waitingOn: ['Finance'], followUp: { key: 'SHFT-7690', merged: 1, total: 2, state: 'waiting' } });
    current.program.attention.waiting = [{ party: 'Finance', rows: [1], since: '2026-12-03T03:00:00Z' }];
    current.program.attention.needs = [{ rows: [2], text: 'Answer the release question', kind: 'question', since: null,
      waitingOn: 'operator', entry: 12 }];
    const publicId = id();
    await session(publicId, { deliveryKey: 'program.admin' });
    expect((await send(publicId, current, PROGRAM_RENDERER)).status).toBe(200);
    const digestOf = ((await (await request(`/p/${publicId}/current`, {}, null)).json()) as Loose).digest;
    expect(JSON.parse(await (await request(`/p/${publicId}/snapshots/${digestOf}`, {}, null)).text())).toEqual(current);
    const refusals: ((cut: Loose) => void)[] = [(cut) => { cut.lines[0].followUp.state = 'lost'; },
      (cut) => { cut.lines[0].followUp.total = 0; }, (cut) => { cut.lines[0].followUp.extra = true; },
      (cut) => { cut.lines[0].followUp.key = 'not a key'; }, (cut) => { cut.program.attention.needs[0].entry = 'twelve'; },
      (cut) => { cut.program.attention.needs[0].entry = 0; }];
    for (const change of refusals) {
      const body = structuredClone(current);
      change(body);
      const refused = id();
      await session(refused, { deliveryKey: 'program.admin' });
      expect((await send(refused, body, PROGRAM_RENDERER)).status).toBe(400);
    }
  });
  it('takes a cut carrying its release readiness, and refuses readiness outside its contract', async () => {
    const current = program();
    current.program.ready = { state: 'failing', base: 'integrate/admin-data', default: 'main', behind: 2,
      at: '2026-12-03T11:00:00Z', items: [{ kind: 'conflict', name: 'README.md', why: null },
        { kind: 'suite', name: 'fullHealth', why: 'FAILED (failures=2)' }], resolved: ['docs/plans/program/epic-1.md'] };
    const unchecked = program();
    unchecked.program.ready = { state: 'unchecked', base: null, default: null, behind: null, at: null, items: [], resolved: [] };
    for (const body of [current, unchecked]) {
      const publicId = id();
      await session(publicId, { deliveryKey: 'program.admin' });
      expect((await send(publicId, body, PROGRAM_RENDERER)).status).toBe(200);
      const digestOf = ((await (await request(`/p/${publicId}/current`, {}, null)).json()) as Loose).digest;
      expect(JSON.parse(await (await request(`/p/${publicId}/snapshots/${digestOf}`, {}, null)).text())).toEqual(body);
    }
    const refusals: ((ready: Loose) => void)[] = [(ready) => { ready.state = 'green'; }, (ready) => { ready.behind = -1; },
      (ready) => { ready.items.push({ kind: 'lint', name: 'x', why: null }); }, (ready) => { ready.extra = true; },
      (ready) => { ready.at = '3 Dec'; }];
    for (const change of refusals) {
      const body = structuredClone(current);
      change(body.program.ready);
      const publicId = id();
      await session(publicId, { deliveryKey: 'program.admin' });
      expect((await send(publicId, body, PROGRAM_RENDERER)).status).toBe(400);
    }
  });

  it('never serves a delivery at /p/', async () => {
    const publicId = id();
    await session(publicId);
    expect((await upload(publicId, 1, fixture())).status).toBe(200);
    expect(readPage(await (await request(`/d/${publicId}`, {}, null)).text()).outside).toBe(shell);
    const current = await (await request(`/d/${publicId}/current`, {}, null)).json() as Loose;
    for (const path of [`/p/${publicId}`, `/p/${publicId}/current`, `/p/${publicId}/snapshots/${current.digest}`])
      expect((await request(path, {}, null)).status).toBe(404);
  });
  it.each([
    ['a delivery cut under the program renderer', () => fixture(), PROGRAM_RENDERER],
    ['a program cut under the delivery renderer', () => program(), RENDERER],
    ['a member link that is not a hosted delivery page', () => { const body = program(); body.lines[0].href = 'http://127.0.0.1:8123/'; return body; }, PROGRAM_RENDERER],
    ['a member link to another kind of page', () => { const body = program(); body.lines[0].href = `https://deliveries.example.com/p/${'a'.repeat(64)}`; return body; }, PROGRAM_RENDERER],
    ['a local path where a line was found', () => { const body = program(); body.lines[0].found = { source: 'record', path: '/Users/operator/state' }; return body; }, PROGRAM_RENDERER],
    ['a credential-named field', () => { const body = program(); body.lines[0].stories[0].token = 'x'; return body; }, PROGRAM_RENDERER],
    ['an older or unknown version', () => { const body = program(); body.schemaVersion = 'hosted-program-snapshot/0'; return body; }, PROGRAM_RENDERER],
    ['a line state the contract does not know', () => { const body = program(); body.lines[0].state = 'Finished'; return body; }, PROGRAM_RENDERER],
    ['a health mark the contract does not know', () => { const body = program(); body.lines[0].marks = [{ kind: 'late' }]; return body; }, PROGRAM_RENDERER],
    ['an attention row naming no line', () => { const body = program(); body.program.attention.needs = [{ rows: [], text: 'x', kind: null, since: null }]; return body; }, PROGRAM_RENDERER],
  ])('refuses %s as an invalid projection', async (_name, make, renderer) => {
    const publicId = id();
    await session(publicId, { deliveryKey: 'program.admin' });
    const answer = await send(publicId, make(), renderer);
    expect([answer.status, ((await answer.json()) as Loose).error]).toEqual([400, 'invalid_projection']);
  });
  it('keeps a program a program: a later cut under the delivery renderer is refused', async () => {
    const publicId = id();
    await session(publicId, { deliveryKey: 'program.admin' });
    expect((await send(publicId, program(), PROGRAM_RENDERER)).status).toBe(200);
    expect((await upload(publicId, 2, fixture())).status).toBe(422);
  });
});
