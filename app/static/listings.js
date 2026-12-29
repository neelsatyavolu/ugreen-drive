/**
 * Folder listings kept in memory, so a folder that was open before (or that the
 * pointer is resting on) shows at once. Every open still asks the NAS; what comes
 * back replaces what was shown. Nothing is stored on disk.
 */

const MAX_LISTINGS = 300;
/** A prefetched listing this recent isn't fetched again by another hover. */
const PREFETCH_FRESH_MS = 10_000;
const MAX_PREFETCHES = 2;

/**
 * The fresh items, with the old object wherever nothing changed: rows are kept per
 * item object (rows.js), so only what changed is drawn again. A changed folder
 * keeps its last size on screen until it's counted again.
 */
export function mergeItems(old, fresh) {
  const before = new Map(old.map((item) => [item.path, item]));
  return fresh.map((item) => {
    const had = before.get(item.path);
    if (!had || had.is_dir !== item.is_dir || had.is_link !== item.is_link) return item;
    if (had.mtime_ns === item.mtime_ns && (item.is_dir || had.size === item.size)) return had;
    if (!item.is_dir || !had._sizeLoaded) return item;
    return { ...item, size: had.size, size_incomplete: had.size_incomplete, _sizeLoaded: true };
  });
}

export function createListings(fetchListing, { now = () => Date.now(), max = MAX_LISTINGS } = {}) {
  let kept = new Map(); // key -> { data, at }, least recently used first
  let inFlight = new Map(); // key -> promise
  const keyOf = (share, path) => `${share}\0${path || ""}`;

  function fetchInto(share, path) {
    const key = keyOf(share, path);
    const store = kept; // clear() swaps the map, so a late answer can't come back
    const flights = inFlight;
    const promise = fetchListing(path)
      .then((data) => {
        const had = store.get(key);
        const items = had ? mergeItems(had.data.items, data.items || []) : data.items || [];
        const listing = { ...data, items };
        // Only the newest request may write: an older one could predate a change.
        // And only for the share that answered: the open share can change meanwhile.
        if (flights.get(key) === promise && (!data.share || data.share === share)) {
          store.delete(key);
          store.set(key, { data: listing, at: now() });
          while (store.size > max) store.delete(store.keys().next().value);
        }
        return listing;
      })
      .catch((error) => {
        // Gone, locked or not allowed any more: don't show it again. (0 = offline.)
        if (error?.status && flights.get(key) === promise) store.delete(key);
        throw error;
      })
      .finally(() => {
        if (flights.get(key) === promise) flights.delete(key);
      });
    flights.set(key, promise);
    return promise;
  }

  return {
    /** The last listing seen for a folder, or null. */
    peek(share, path) {
      return kept.get(keyOf(share, path))?.data || null;
    },
    /** Ask the NAS. `join` accepts a request already on its way (a hover's). */
    load(share, path, { join = false } = {}) {
      return (join && inFlight.get(keyOf(share, path))) || fetchInto(share, path);
    },
    /** Fetch a folder the user is about to open. Best effort. */
    prefetch(share, path) {
      const key = keyOf(share, path);
      const hit = kept.get(key);
      if (inFlight.has(key) || inFlight.size >= MAX_PREFETCHES || (hit && now() - hit.at < PREFETCH_FRESH_MS)) return;
      fetchInto(share, path).catch(() => {});
    },
    /** Forget folders whose contents were just changed. */
    invalidate(share, paths) {
      for (const path of paths) {
        kept.delete(keyOf(share, path));
        inFlight.delete(keyOf(share, path));
      }
    },
    /** Forget everything (signed out, or a personal folder locked). */
    clear() {
      kept = new Map();
      inFlight = new Map();
    },
  };
}
