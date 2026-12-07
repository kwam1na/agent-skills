// Whether the page is still a prerender: drawn ahead, in the background, for a reader who pointed at its link and has
// not opened it yet. A page's reads and timers wait until it is shown, so one pointed at and never opened costs one
// page load and its assets. Browsers without prerendering never set it.
export const prerendering = () => (document as Document & { prerendering?: boolean }).prerendering === true;

/**
 * Starts and stops a page's store with the page: once its served cut is settled (`settled()`), while it is shown, not
 * prerendered, and not hidden by pagehide. Returns the call that marks the cut settled.
 */
export function runWhileShown(store: { start(): void; stop(): void }): () => void {
  let settled = false,
    hidden = false;
  const begin = () => {
    if (settled && !hidden && !prerendering()) store.start();
  };
  // Opened, a prerendered page reads at once: its cut may be as old as the prerender, however long it was held.
  document.addEventListener("prerenderingchange", () => {
    store.stop();
    begin();
  });
  addEventListener("pagehide", () => {
    hidden = true;
    store.stop();
  });
  addEventListener("pageshow", () => {
    hidden = false;
    begin();
  });
  return () => {
    settled = true;
    begin();
  };
}
