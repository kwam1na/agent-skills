// The pending bar at the top of a hosted page. Its stylesheet shows it only after 300ms, so a page that draws sooner
// never shows it. Once shown it stays at least 400ms, so it never flickers.
const SHOWN_FOR_MS = 400;

/** Watches the page's pending bar and returns the call that ends it: at once if it never showed, else once it has stayed 400ms. */
export function pendingBar(bar: HTMLElement | null, now: () => number = () => performance.now()): () => void {
  let shownAt: number | null = null;
  let ended = false;
  bar?.addEventListener("animationstart", (event) => {
    if ((event as AnimationEvent).animationName === "hosted-pending-show" && shownAt === null) shownAt = now();
  });
  return function end() {
    if (!bar || ended) return;
    ended = true;
    if (shownAt === null) return bar.remove();
    setTimeout(() => bar.remove(), Math.max(0, SHOWN_FOR_MS - (now() - shownAt)));
  };
}
