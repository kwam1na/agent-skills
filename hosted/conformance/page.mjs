// A served page as the conformance suite reads it: its one inline script, the hosted-cut block holding the current
// cut, and the page around that block. The viewer's own tests read pages through the same rules. Imports nothing, so
// it loads under Node and under the Worker's test runtime alike.

/** The block's opening tag, exactly. Any other inline script, of any type, breaks the page's rule. */
export const CUT_OPEN = '<script type="application/json" id="hosted-cut">';
const CLOSE = "</script>";
// Inside the block these are always escaped, so the block can never end early, open markup or break a script parser.
const UNESCAPED = /[<>&\u2028\u2029]/;

class PageError extends Error {}

/**
 * Splits a served page into its hosted-cut block and the page around it: `{ receipt, snapshot, raw, outside }`.
 * Throws, naming the rule broken, when the page holds any inline script but that block, or the block is not exactly
 * `{"receipt": {...}, "snapshot": "<text>"}`, escaped.
 */
export function readPage(text) {
  const inline = [...text.matchAll(/<script\b[^>]*>/gi)].filter((tag) => !/\ssrc\s*=/i.test(tag[0]));
  if (inline.length !== 1)
    throw new PageError(`the page holds ${inline.length} inline scripts, not exactly the hosted-cut block`);
  const [tag] = inline;
  if (tag[0] !== CUT_OPEN) throw new PageError(`the page's inline script opens ${tag[0]}, not the hosted-cut block`);
  const start = tag.index + tag[0].length;
  const length = text.slice(start).search(/<\/script/i);
  if (length < 0 || text.slice(start + length, start + length + CLOSE.length) !== CLOSE)
    throw new PageError("the hosted-cut block is not closed by </script>");
  const raw = text.slice(start, start + length);
  if (UNESCAPED.test(raw)) throw new PageError("the hosted-cut block holds an unescaped <, >, &, U+2028 or U+2029");
  let value;
  try {
    value = JSON.parse(raw);
  } catch {
    throw new PageError("the hosted-cut block is not JSON");
  }
  if (!value || typeof value !== "object" || Array.isArray(value) || Object.keys(value).sort().join(",") !== "receipt,snapshot")
    throw new PageError("the hosted-cut block's keys are not exactly receipt and snapshot");
  if (!value.receipt || typeof value.receipt !== "object" || Array.isArray(value.receipt) || typeof value.snapshot !== "string")
    throw new PageError("the hosted-cut block's receipt is not an object or its snapshot is not a string");
  return { receipt: value.receipt, snapshot: value.snapshot, raw,
    outside: text.slice(0, tag.index) + text.slice(start + length + CLOSE.length) };
}

/**
 * What JavaScript would write differently from the publisher's Python, or a page would misread, as one JSON object:
 * `&`, `<`, `>`, `</script>`, U+2028, U+2029, the replacement patterns `$&` and `$'`, a float written `1e-07`, and an
 * integer-like key sorted after a string key, as `json.dumps(sort_keys=True, ensure_ascii=False)` writes them.
 */
export const AWKWARD = '{"-a":"A & B </script><b>bold</b> $& $\' \u2028 \u2029 >","1":1e-07}';

/** A snapshot's exact text: `body` with AWKWARD placed in its document, as the publisher would have written it. */
export function awkwardSnapshot(body) {
  const marker = '"hostedCutProbe":null';
  const text = JSON.stringify({ ...body, document: { ...body.document, hostedCutProbe: null } });
  if (text.split(marker).length !== 2) throw new Error("awkwardSnapshot: the body already holds the probe");
  return text.replace(marker, () => `"hostedCutProbe":${AWKWARD}`);
}
