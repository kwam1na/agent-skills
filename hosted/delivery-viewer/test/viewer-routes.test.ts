import { env } from "cloudflare:workers";
import { describe, it, expect } from "vitest";
import legacyFixture from "./fixtures/snapshot-v2.json";
import { assets, shell, shellRenderer, retainedShells, speculationRules } from "../src/generated-assets";
import { digest, LEGACY_RENDERER } from "../src/protocol";
import { createService } from "../src/core/service";
import type { Current, DeliveryEndpoint } from "../src/core/deliveries";
import { CUT_OPEN, awkwardSnapshot, readPage } from "../../conformance/page.mjs";
import { id, session, upload, request, route, sql, fixture } from "./helpers";
const SHELL_CSP =
  "default-src 'none'; script-src 'self'; style-src 'self'; style-src-attr 'none'; connect-src 'self'; img-src 'none'; font-src 'self'; object-src 'none'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'";
type Loose = Record<string, any>;
const bytesOf = (text: string) => new TextEncoder().encode(text);
/** /current, the page and /current again, so the page's receipt can be bounded by the two reads around it. */
async function served(path: string) {
  const before = (await (await request(`${path}/current`, {}, null)).json()) as Loose;
  const response = await request(path, {}, null);
  const text = await response.text();
  const after = (await (await request(`${path}/current`, {}, null)).json()) as Loose;
  return { before, response, text, after };
}
/** The page's receipt is /current's, its serverNow and stale stamped as it was served, between the reads around it. */
function holdsCurrent(receipt: Loose, before: Loose, after: Loose) {
  expect({ ...receipt, serverNow: 0, stale: false }).toEqual({ ...before, serverNow: 0, stale: false });
  expect(receipt.serverNow).toBeGreaterThanOrEqual(before.serverNow);
  expect(receipt.serverNow).toBeLessThanOrEqual(after.serverNow);
  if (before.stale === after.stale) expect(receipt.stale).toBe(before.stale);
}
const rendererOf = (page: string) => /data-renderer="([^"]+)"/.exec(page)![1];
/** The Speculation-Rules header a current shell's response carries: the one rules asset, as a structured string. */
const RULES_HEADER = `"${speculationRules}"`;
describe("trusted hosted shell boundary", () => {
  it("serves the current shell with its current cut only for a committed capability", async () => {
    const publicId = id();
    expect((await request(`/d/${publicId}`, {}, null)).status).toBe(404);
    expect(
      await sql(
        publicId,
        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE '_cf_%' AND name NOT LIKE 'sqlite_%'",
      ),
    ).toEqual([]);
    await session(publicId);
    expect((await request(`/d/${publicId}`, {}, null)).status).toBe(404);
    const body = fixture();
    const stored = JSON.stringify(body);
    await upload(publicId, 1, stored);
    const { before, response, text, after } = await served(`/d/${publicId}`);
    expect(response.status).toBe(200);
    expect(response.headers.get("Content-Type")).toContain("text/html");
    expect(response.headers.get("Cache-Control")).toBe("no-store");
    expect(response.headers.get("Content-Security-Policy")).toBe(SHELL_CSP);
    // Exactly one inline script, the cut block, holding the receipt /current answers and the stored bytes.
    const cut = readPage(text);
    holdsCurrent(cut.receipt, before, after);
    expect(bytesOf(cut.snapshot)).toEqual(bytesOf(stored));
    // With the block taken out, the page is the built shell, byte for byte, and holds nothing of the publisher's.
    expect(cut.outside).toBe(shell);
    const outside = cut.outside;
    expect(outside).toContain('id="hosting-status"');
    expect(outside).not.toMatch(/hosting-strip|hosting-times|<aside/);
    expect(outside).not.toMatch(/https?:\/\//);
    expect(outside).toContain('src="/assets/');
    expect(outside).not.toContain("sourceFingerprint");
    expect(outside).not.toContain(body.sourceFingerprint);
    expect(outside).not.toContain(publicId);
    // The renderer the shell adds once it holds a cut is preloaded, by a header the shell's bytes don't carry.
    expect(response.headers.get("Link")).toBe(`<${rendererOf(text)}>; rel=preload; as=script`);
    expect(rendererOf(text)).toBe(shellRenderer);
    // Links to hub and delivery pages are prerendered on intent, by rules the shell's bytes don't carry either.
    expect(response.headers.get("Speculation-Rules")).toBe(RULES_HEADER);
  });
  it("escapes what would end the block, and keeps the bytes JavaScript would re-serialize differently", async () => {
    const publicId = id();
    await session(publicId);
    const stored = awkwardSnapshot(fixture());
    // The awkward text is in the stored bytes as the publisher's Python writes it.
    for (const raw of ["</script>", "&", ">", "\u2028", "\u2029", "1e-07", '"-a":', "$&"]) expect(stored).toContain(raw);
    expect(stored.indexOf('"-a":')).toBeLessThan(stored.indexOf('"1":1e-07'));
    expect((await upload(publicId, 1, stored)).status).toBe(200);
    const { text, before, after } = await served(`/d/${publicId}`);
    const cut = readPage(text);
    expect(cut.raw).not.toMatch(/[<>&\u2028\u2029]/);
    for (const escape of ["\\u003c/script\\u003e", "\\u0026", "\\u003e", "\\u2028", "\\u2029"]) expect(cut.raw).toContain(escape);
    expect(bytesOf(cut.snapshot)).toEqual(bytesOf(stored));
    expect(cut.snapshot).toContain("$& $'");
    expect(cut.outside).toBe(shell);
    holdsCurrent(cut.receipt, before, after);
  });
  it("keeps a leading byte-order mark, so the embedded text encodes back to the stored bytes", async () => {
    const publicId = id();
    await session(publicId);
    const stored = "\ufeff" + JSON.stringify(fixture());
    expect((await upload(publicId, 1, stored)).status).toBe(200);
    const cut = readPage((await served(`/d/${publicId}`)).text);
    expect(bytesOf(cut.snapshot)).toEqual(bytesOf(stored));
    expect(cut.snapshot.charCodeAt(0)).toBe(0xfeff);
  });
  async function retainedDelivery() {
    const publicId = id();
    await session(publicId);
    const body = JSON.stringify(legacyFixture);
    expect((await request(route(publicId, "snapshots"), { method: "POST", body, headers: { "X-Renderer-Version": LEGACY_RENDERER,
      "X-Writer-Epoch": "1", "X-Snapshot-Sequence": "1", "X-Snapshot-Digest": await digest(bytesOf(body)) } })).status).toBe(200);
    return publicId;
  }
  it("serves a retained renderer's frozen shell with no cut, no preload and no rules", async () => {
    const publicId = await retainedDelivery();
    const response = await request(`/d/${publicId}`, {}, null);
    expect(response.status).toBe(200);
    const text = await response.text();
    expect(text).toBe(retainedShells[LEGACY_RENDERER]);
    expect(text).not.toContain("hosted-cut");
    expect(response.headers.get("Link")).toBeNull();
    expect(response.headers.get("Speculation-Rules")).toBeNull();
    expect(response.headers.get("Content-Security-Policy")).toBe(SHELL_CSP);
  });
  it("refuses to prerender a retained renderer's page, and serves it when it is opened", async () => {
    // A hub or delivery page can't tell a link to a v2 delivery from one to a current delivery, so the page refuses the
    // prerender itself: its frozen viewer would otherwise poll while hidden.
    const publicId = await retainedDelivery();
    for (const purpose of ["prefetch;prerender", "prefetch; prerender"]) {
      const refused = await request(`/d/${publicId}`, { headers: { "Sec-Purpose": purpose } }, null);
      expect(refused.status).toBe(503);
      expect(await refused.text()).toBe("");
      expect(refused.headers.get("Speculation-Rules")).toBeNull();
    }
    // Opened, or only prefetched, it is served.
    for (const purpose of [null, "prefetch"]) {
      const opened = await request(`/d/${publicId}`, purpose ? { headers: { "Sec-Purpose": purpose } } : {}, null);
      expect(opened.status).toBe(200);
      expect(await opened.text()).toBe(retainedShells[LEGACY_RENDERER]);
    }
    // A current delivery's page is prerendered like any other request.
    const current = id();
    await session(current);
    await upload(current, 1, JSON.stringify(fixture()));
    const prerendered = await request(`/d/${current}`, { headers: { "Sec-Purpose": "prefetch;prerender" } }, null);
    expect(prerendered.status).toBe(200);
    expect(readPage(await prerendered.text()).outside).toBe(shell);
    expect(prerendered.headers.get("Speculation-Rules")).toBe(RULES_HEADER);
  });
  it("serves the shell alone, with status 200, when its snapshot's blob is missing", async () => {
    const publicId = id();
    await session(publicId);
    const stored = JSON.stringify(fixture());
    await upload(publicId, 1, stored);
    await env.SNAPSHOTS.delete(`${publicId}/1/1/${await digest(bytesOf(stored))}`);
    expect((await request(`/d/${publicId}/snapshots/${await digest(bytesOf(stored))}`, {}, null)).status).toBe(503);
    const response = await request(`/d/${publicId}`, {}, null);
    expect(response.status).toBe(200);
    expect(await response.text()).toBe(shell);
    expect(response.headers.get("Link")).toBe(`<${shellRenderer}>; rel=preload; as=script`);
    expect(response.headers.get("Speculation-Rules")).toBe(RULES_HEADER);
  });
  it("serves the shell alone, with status 200, when a commit lands between the pointer read and the snapshot read", async () => {
    const publicId = id();
    await session(publicId);
    await upload(publicId);
    const pointer = (await (await request(`/d/${publicId}/current`, {}, null)).json()) as Current;
    let asked = 0;
    // The pointer read sees the first cut; by the snapshot read, the next commit has moved it, so that digest is gone.
    const moved: DeliveryEndpoint = {
      current: async () => ({ ok: true, value: pointer }),
      snapshot: async () => { asked++; return { ok: false, error: "not_found", status: 404 }; },
    } as unknown as DeliveryEndpoint;
    const service = createService({ deliveries: () => moved, publishers: { expected: async () => null } });
    const response = await service.fetch(new Request(`https://service.test/d/${publicId}`));
    expect([response.status, asked]).toEqual([200, 1]);
    expect(await response.text()).toBe(shell);
    expect(response.headers.get("Content-Security-Policy")).toBe(SHELL_CSP);
    expect(response.headers.get("Cache-Control")).toBe("no-store");
    expect(response.headers.get("Speculation-Rules")).toBe(RULES_HEADER);
  });
  it("lets no inline script but the cut block through the page guard", () => {
    const page = shell.replace("</body>", () => `${CUT_OPEN}{"receipt":{},"snapshot":""}</script></body>`);
    expect(readPage(page).outside).toBe(shell);
    // A script of any runnable type, beside the block or in its place, is refused.
    for (const tag of ["<script>", '<script type="module">', '<script type="text/javascript">']) {
      expect(() => readPage(page.replace("</body>", () => `${tag}alert(1)</script></body>`))).toThrow(/inline scripts/);
      expect(() => readPage(page.replace(CUT_OPEN, tag))).toThrow(/not the hosted-cut block/);
    }
    expect(() => readPage(shell)).toThrow(/0 inline scripts/);
    expect(() => readPage(page.replace('"snapshot":""', '"snapshot":"","id":"x"'))).toThrow(/exactly receipt and snapshot/);
    expect(() => readPage(page.replace('"snapshot":""', '"snapshot":"&"'))).toThrow(/unescaped/);
  });
});

describe("fixed content-addressed asset routes", () => {
  it("serves only trusted exact build paths with MIME, privacy and immutable cache headers", async () => {
    // Both delivery versions retain their renderer, viewer and stylesheet, and the program hub has its own three. They
    // share eight fonts and three licences.
    // They also share one speculation rules file.
    expect(Object.keys(assets)).toHaveLength(2 * 3 + 3 + 8 + 3 + 1);
    const fonts = Object.values(assets).filter((asset) => asset.type === "font/woff2");
    expect(fonts).toHaveLength(8);
    expect(fonts.every((asset) => asset.encoding === "base64")).toBe(true);
    for (const [path, asset] of Object.entries(assets)) {
      const bytes =
        asset.encoding === "base64"
          ? Uint8Array.from(atob(asset.body), (c) => c.charCodeAt(0))
          : new TextEncoder().encode(asset.body);
      const sum = await digest(bytes);
      expect(path).toContain(sum);
      expect(path).toMatch(/^\/assets\/[a-f0-9]{64}\.(js|css|woff2|txt|json)$/);
      const response = await request(path, {}, null);
      expect(response.status).toBe(200);
      const served = new Uint8Array(await response.arrayBuffer());
      // The same bytes, compared by their sha256: matching them element by element took 20s and more on a loaded runner.
      expect(await digest(served)).toBe(sum);
      if (asset.type === "font/woff2")
        expect(new TextDecoder().decode(served.slice(0, 4))).toBe("wOF2");
      expect(response.headers.get("Content-Type")).toBe(asset.type);
      expect(response.headers.get("Cache-Control")).toBe(
        "public, max-age=31536000, immutable",
      );
      expect(response.headers.get("X-Content-Type-Options")).toBe("nosniff");
      expect(response.headers.get("Referrer-Policy")).toBe("no-referrer");
      expect(response.headers.get("X-Robots-Tag")).toBe(
        "noindex, nofollow, noarchive",
      );
      expect((await request(path, { method: "POST" }, null)).status).toBe(404);
    }
    // The stylesheet's fonts are these served files, and it names no other origin.
    const css = Object.values(assets).find((asset) => asset.type.startsWith("text/css"))!.body;
    const urls = [...css.matchAll(/url\(([^)]+)\)/g)].map((match) => match[1]);
    expect(urls.length).toBeGreaterThanOrEqual(8);
    for (const url of urls) expect(assets[url]?.type).toBe("font/woff2");
    expect(css).not.toMatch(/https?:\/\/|@import/);
    for (const family of ["Newsreader", "Geist", "Geist Mono"])
      expect(css).toContain(`@font-face { font-family: "${family}";`);
    // The rules prerender same-origin hub and delivery links once the reader points at one, and nothing else.
    const rules = assets[speculationRules];
    expect(rules.type).toBe("application/speculationrules+json");
    const value = JSON.parse(rules.body) as Loose;
    expect(value).toEqual({ prerender: [{ source: "document", eagerness: "moderate",
      where: { or: [{ href_matches: "/d/*" }, { href_matches: "/p/*" }] } }] });
    const patterns = value.prerender[0].where.or.map((rule: Loose) => rule.href_matches as string);
    const origin = "https://service.test";
    // Each pattern is a path, so it matches only on the page's own origin.
    const matched = (href: string) => patterns.some((pattern: string) => {
      const url = new URL(href, `${origin}/p/${"a".repeat(64)}`);
      return url.origin === origin && url.pathname.startsWith(pattern.slice(0, -1));
    });
    for (const pattern of patterns) expect(pattern).toMatch(/^\/[dp]\/\*$/);
    expect([`/p/${"b".repeat(64)}`, `/d/${"c".repeat(64)}`, `${origin}/d/${"c".repeat(64)}`].map(matched)).toEqual([true, true, true]);
    expect(["https://github.com/acme/app/pull/1", `https://other.test/d/${"c".repeat(64)}`, "/assets/x.js", "/api/v1/repos/acme/deliveries"].map(matched))
      .toEqual([false, false, false, false]);
    for (const path of [
      "/assets/",
      "/assets/history.js",
      `/assets/${"0".repeat(64)}.js`,
      "/assets/../../secrets",
      "/d/unknown",
    ])
      expect((await request(path, {}, null)).status).toBe(404);
  });
});
