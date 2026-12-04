// A program hub's cuts at the ingestion boundary: its own renderer, its own contract, and its own routes, kept apart
// from a delivery's in both directions.
import { describe, it, expect } from 'vitest';
import programFixture from '../../../tests/fixtures/delivery-views/hosted/program/valid-releasing.json';
import { id, session, request, route, upload, fixture, TOKEN } from './helpers';
import { PROGRAM_RENDERER, RENDERER, digest } from '../src/protocol';
import { programShell, shell } from '../src/generated-assets';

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
    const page = await request(`/p/${publicId}`, {}, null);
    expect(page.status).toBe(200);
    expect(await page.text()).toBe(programShell);
    const current = await (await request(`/p/${publicId}/current`, {}, null)).json() as Loose;
    expect([current.rendererVersion, current.stale, current.staleAfterMs]).toEqual([PROGRAM_RENDERER, false, 120000]);
    expect(JSON.parse(await (await request(`/p/${publicId}/snapshots/${current.digest}`, {}, null)).text())).toEqual(program());
    // Never as a delivery's page.
    for (const path of [`/d/${publicId}`, `/d/${publicId}/current`, `/d/${publicId}/snapshots/${current.digest}`])
      expect((await request(path, {}, null)).status).toBe(404);
  });
  it('never serves a delivery at /p/', async () => {
    const publicId = id();
    await session(publicId);
    expect((await upload(publicId, 1, fixture())).status).toBe(200);
    expect(await (await request(`/d/${publicId}`, {}, null)).text()).toBe(shell);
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
