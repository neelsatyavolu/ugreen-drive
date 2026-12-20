// Keyed, progressive list rendering (app/static/rows.js).
const { test } = require('node:test');
const assert = require('node:assert/strict');
const { pathToFileURL } = require('node:url');
const path = require('node:path');

const load = () => import(pathToFileURL(path.join(__dirname, '../app/static/rows.js')).href);

/** Just enough of the DOM for rows.js, counting the operations that cost layout. */
class Node {
  constructor(name) { this.name = name; this.parentNode = null; this.children = []; }
  get firstElementChild() { return this.children[0] || null; }
  get nextElementSibling() {
    const p = this.parentNode;
    if (!p) return null;
    return p.children[p.children.indexOf(this) + 1] || null;
  }
  remove() {
    const p = this.parentNode;
    if (!p) return;
    p.ops.removed += 1;
    p.children.splice(p.children.indexOf(this), 1);
    this.parentNode = null;
  }
  replaceWith(node) {
    const p = this.parentNode;
    node.remove();
    p.ops.inserted += 1;
    p.children[p.children.indexOf(this)] = node;
    node.parentNode = p;
    this.parentNode = null;
  }
}
class Container extends Node {
  constructor() { super('container'); this.ops = { inserted: 0, removed: 0 }; }
  insertBefore(node, ref) {
    if (node.parentNode === this) { this.children.splice(this.children.indexOf(node), 1); }
    else if (node.parentNode) node.remove();
    this.ops.inserted += 1;
    const at = ref ? this.children.indexOf(ref) : this.children.length;
    this.children.splice(at, 0, node);
    node.parentNode = this;
  }
  append(...nodes) { for (const n of nodes) this.insertBefore(n, null); }
  names() { return this.children.map((n) => n.name); }
  resetOps() { this.ops = { inserted: 0, removed: 0 }; }
}

function harness({ firstBatch = 2, batch = 2 } = {}) {
  const frames = [];
  return { frames, schedule: (fn) => frames.push(fn), firstBatch, batch };
}
const runFrames = (frames) => { while (frames.length) frames.shift()(); };

function setup(rows, opts) {
  const h = harness(opts);
  const built = [];
  const state = { selected: new Set() };
  const sig = (item, index) => `${index}|${state.selected.has(item.path) ? 1 : 0}`;
  const build = (item) => { built.push(item.path); return new Node(item.path); };
  return { h, built, state, sig, build, items: rows.map((p) => ({ path: p })) };
}

test('reconcileChildren puts nodes in order and drops the rest', async () => {
  const { reconcileChildren } = await load();
  const c = new Container();
  const [a, b, x, d] = ['a', 'b', 'x', 'd'].map((n) => new Node(n));
  c.append(a, x, b);
  c.resetOps();
  reconcileChildren(c, [a, b, d]);
  assert.deepEqual(c.names(), ['a', 'b', 'd']);
  // x is removed, d appended; a and b don't move.
  assert.deepEqual(c.ops, { inserted: 1, removed: 1 });
});

test('a new list shows a first batch at once and the rest on later frames', async () => {
  const { createRowRenderer } = await load();
  const t = setup(['a', 'b', 'c', 'd', 'e']);
  const r = createRowRenderer(t.h);
  const c = new Container();
  let done = 0;
  r.render(c, t.items, { signature: t.sig, build: t.build, onDone: () => { done += 1; } });
  assert.deepEqual(c.names(), ['a', 'b']);
  assert.equal(done, 0);
  runFrames(t.h.frames);
  assert.deepEqual(c.names(), ['a', 'b', 'c', 'd', 'e']);
  assert.equal(done, 1);
});

test('re-rendering after one change rebuilds only that row and moves nothing', async () => {
  const { createRowRenderer } = await load();
  const t = setup(['a', 'b', 'c', 'd', 'e'], { firstBatch: 100, batch: 100 });
  const r = createRowRenderer(t.h);
  const c = new Container();
  r.render(c, t.items, { signature: t.sig, build: t.build });
  const before = [...c.children];
  t.built.length = 0;
  c.resetOps();
  t.state.selected.add('c');
  r.render(c, t.items, { signature: t.sig, build: t.build });
  assert.deepEqual(t.built, ['c']);
  assert.deepEqual(c.ops, { inserted: 1, removed: 1 }, 'only the changed row is swapped in');
  assert.equal(c.children[0], before[0]);
  assert.equal(c.children[4], before[4]);
  assert.notEqual(c.children[2], before[2]);
});

test('more changed rows than one frame allows keep their old nodes until rebuilt', async () => {
  const { createRowRenderer } = await load();
  const t = setup(['a', 'b', 'c', 'd', 'e'], { firstBatch: 100, batch: 100 });
  const r = createRowRenderer(t.h);
  const c = new Container();
  r.render(c, t.items, { signature: t.sig, build: t.build });
  const r2 = createRowRenderer({ ...t.h, firstBatch: 1, batch: 1 });
  // Same container, renderer with a tiny budget: seed its cache by rendering once.
  r2.render(c, t.items, { signature: t.sig, build: t.build });
  runFrames(t.h.frames);
  for (const p of ['a', 'b', 'c', 'd', 'e']) t.state.selected.add(p);
  c.resetOps();
  r2.render(c, t.items, { signature: t.sig, build: t.build });
  // All five rows still on screen (four of them stale): the only removal is the
  // one row swapped for its rebuilt node, nothing below it is torn down.
  assert.equal(c.children.length, 5);
  assert.equal(c.ops.removed, 1);
  runFrames(t.h.frames);
  assert.equal(c.children.length, 5);
  assert.equal(c.ops.removed, 1, 'later rebuilds swap rows in place');
  // Every row ends up rebuilt with the new signature.
  t.built.length = 0;
  r2.render(c, t.items, { signature: t.sig, build: t.build });
  assert.deepEqual(t.built, []);
});

test('a newer render cancels the frames of an older one', async () => {
  const { createRowRenderer } = await load();
  const t = setup(['a', 'b', 'c', 'd']);
  const r = createRowRenderer(t.h);
  const c = new Container();
  r.render(c, t.items, { signature: t.sig, build: t.build });
  const other = ['x', 'y'].map((p) => ({ path: p }));
  r.render(c, other, { signature: t.sig, build: t.build });
  runFrames(t.h.frames);
  assert.deepEqual(c.names(), ['x', 'y']);
});

test('flush builds waiting rows now, and nodeFor finds a row by path', async () => {
  const { createRowRenderer } = await load();
  const t = setup(['a', 'b', 'c', 'd', 'e']);
  const r = createRowRenderer(t.h);
  const c = new Container();
  let done = 0;
  r.render(c, t.items, { signature: t.sig, build: t.build, onDone: () => { done += 1; } });
  assert.equal(r.nodeFor('e'), null);
  r.flush();
  assert.deepEqual(c.names(), ['a', 'b', 'c', 'd', 'e']);
  assert.equal(r.nodeFor('e'), c.children[4]);
  assert.equal(done, 1);
  runFrames(t.h.frames); // the old frame is a no-op now
  assert.equal(done, 1);
});

test('reordering moves rows instead of rebuilding them when the index is not in the signature', async () => {
  const { createRowRenderer } = await load();
  const t = setup(['a', 'b', 'c'], { firstBatch: 100, batch: 100 });
  const r = createRowRenderer(t.h);
  const c = new Container();
  const sig = (item) => item.path;
  r.render(c, t.items, { signature: sig, build: t.build });
  t.built.length = 0;
  r.render(c, [...t.items].reverse(), { signature: sig, build: t.build });
  assert.deepEqual(c.names(), ['c', 'b', 'a']);
  assert.deepEqual(t.built, []);
});
