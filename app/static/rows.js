/**
 * Keyed, progressive rendering for long file lists.
 *
 * The list used to throw away and rebuild every row on each render, so ticking
 * one checkbox in a 5,000-item folder rebuilt ~77,000 DOM nodes (~0.4 s). Here
 * each row node is kept per item object with a signature of what it shows; a
 * render reuses every row whose signature is unchanged and rebuilds only the
 * rest. New rows are built in batches (a screenful first, the rest on later
 * frames), so a big folder appears at once instead of after the whole list is
 * built.
 */

/** Rows built in the first frame of a render: comfortably more than a screenful. */
export const FIRST_BATCH = 150;
/** New rows built per later frame. */
export const BATCH = 400;

/**
 * Make container's element children exactly `nodes`, in order, touching only
 * what differs. Nodes after `nodes.length` are removed.
 */
export function reconcileChildren(container, nodes) {
  const wanted = new Set(nodes);
  let at = container.firstElementChild;
  for (const node of nodes) {
    // Drop stale nodes first: inserting before one would shift every later row.
    while (at && !wanted.has(at)) {
      const next = at.nextElementSibling;
      at.remove();
      at = next;
    }
    if (at === node) {
      at = at.nextElementSibling;
    } else {
      container.insertBefore(node, at);
    }
  }
  while (at) {
    const next = at.nextElementSibling;
    at.remove();
    at = next;
  }
}

/**
 * One renderer per container (the list and the grid each get their own: a
 * row node can't be shown in both).
 *
 * render(container, items, { signature, build, keyOf, onDone })
 *   signature(item, index) -> string: everything build() shows or captures
 *   build(item, index) -> Element
 *   onDone(): called once every row is in place
 */
export function createRowRenderer({
  schedule = (fn) => requestAnimationFrame(fn),
  firstBatch = FIRST_BATCH,
  batch = BATCH,
} = {}) {
  let cache = new WeakMap(); // item -> { node, sig }
  let byKey = new Map();
  let generation = 0;
  let pending = null; // finishes the render in progress, synchronously

  function render(container, items, { signature, build, keyOf = (item) => item.path, onDone } = {}) {
    const gen = ++generation;
    const nodes = [];
    const keys = new Map();
    byKey = keys;
    let index = 0; // next item not placed yet
    const stale = []; // [index, sig]: placed with its old node, rebuild when there's budget

    const rebuild = (at, sig) => {
      const item = items[at];
      const node = build(item, at);
      cache.set(item, { node, sig });
      keys.set(keyOf(item), node);
      return node;
    };

    // Each item's signature is computed once per render. Up to `budget` changed rows
    // are rebuilt per frame (reused rows are free). A changed row past the budget
    // keeps showing its old node until a later frame; only an item with no node at
    // all ends the frame's pass, so the rows below it are never torn down.
    const step = (budget) => {
      let built = 0;
      while (stale.length && built < budget) {
        const [at, sig] = stale.shift();
        const old = nodes[at];
        nodes[at] = rebuild(at, sig);
        if (old.parentNode === container) old.replaceWith(nodes[at]);
        built += 1;
      }
      const from = index;
      for (; index < items.length; index += 1) {
        const item = items[index];
        const sig = signature(item, index);
        const hit = cache.get(item);
        let node;
        if (hit && hit.sig === sig) {
          node = hit.node;
          keys.set(keyOf(item), node);
        } else if (built < budget) {
          node = rebuild(index, sig);
          built += 1;
        } else if (hit) {
          node = hit.node;
          keys.set(keyOf(item), node);
          stale.push([index, sig]);
        } else {
          break;
        }
        nodes.push(node);
      }
      if (from === 0) reconcileChildren(container, nodes);
      else if (index > from) container.append(...nodes.slice(from, index));
      return index >= items.length && stale.length === 0;
    };

    let finished = false;
    const finish = () => {
      finished = true;
      pending = null;
      if (onDone) onDone();
    };

    if (step(firstBatch)) {
      finish();
      return;
    }
    const next = () => {
      if (gen !== generation || finished) return;
      if (step(batch)) finish();
      else schedule(next);
    };
    pending = () => {
      if (gen !== generation || finished) return;
      step(Infinity);
      finish();
    };
    schedule(next);
  }

  return {
    render,
    /** Build any rows still waiting for a frame, right now. */
    flush() {
      if (pending) pending();
    },
    /** The row node shown for a key (item path), if it has been built. */
    nodeFor(key) {
      return byKey.get(key) || null;
    },
    /** Build this item's row again next time it's shown. */
    forget(item) {
      cache.delete(item);
    },
    /** Drop every cached row (e.g. when what rows show changes for all items). */
    reset() {
      generation += 1;
      pending = null;
      cache = new WeakMap();
      byKey = new Map();
    },
  };
}
