// Folder listings kept in memory (app/static/listings.js).
const { test } = require('node:test');
const assert = require('node:assert/strict');
const { pathToFileURL } = require('node:url');
const path = require('node:path');

const load = () => import(pathToFileURL(path.join(__dirname, '../app/static/listings.js')).href);
const file = (name, extra = {}) => ({ name, path: name, is_dir: false, is_link: false, size: 1, mtime_ns: 1, ...extra });

/** A NAS whose answers are released by hand. */
function nas() {
  const asked = [];
  return { asked, fetch: (p) => new Promise((resolve, reject) => asked.push({ path: p, resolve, reject })) };
}

test('a folder opened before is there at once, per share', async () => {
  const { createListings } = await load();
  const listings = createListings(async (p) => ({ path: p, items: [file('a')] }));
  assert.equal(listings.peek('Main', 'x'), null);
  await listings.load('Main', 'x');
  assert.equal(listings.peek('Main', 'x').items[0].name, 'a');
  assert.equal(listings.peek('Other', 'x'), null);
});

test('unchanged items keep their object, so their rows are not rebuilt', async () => {
  const { mergeItems } = await load();
  const a = file('a'); const b = file('b');
  const out = mergeItems([a, b], [file('a'), file('b', { mtime_ns: 2 }), file('c')]);
  assert.equal(out[0], a);
  assert.notEqual(out[1], b);
  assert.equal(out[1].mtime_ns, 2);
  assert.equal(out.length, 3);
});

test('a changed folder keeps showing its last size until it is counted again', async () => {
  const { mergeItems } = await load();
  const had = file('d', { is_dir: true, size: 500, _sizeLoaded: true, size_incomplete: false });
  const [out] = mergeItems([had], [file('d', { is_dir: true, size: 0, mtime_ns: 9 })]);
  assert.equal(out.size, 500);
  assert.equal(out._sizeLoaded, true);
  assert.equal(out.mtime_ns, 9);
});

test('opening a folder joins the request its hover started; a refresh does not', async () => {
  const { createListings } = await load();
  const { asked, fetch } = nas();
  const listings = createListings(fetch);
  listings.prefetch('Main', 'x');
  const opened = listings.load('Main', 'x', { join: true });
  assert.equal(asked.length, 1);
  const refreshed = listings.load('Main', 'x');
  assert.equal(asked.length, 2);
  asked[1].resolve({ items: [file('new')] });
  await refreshed;
  asked[0].resolve({ items: [file('old')] });
  await opened;
  assert.equal(listings.peek('Main', 'x').items[0].name, 'new', 'the older answer must not win');
});

test('an answer that was on its way when the folder changed is not kept', async () => {
  const { createListings } = await load();
  const { asked, fetch } = nas();
  const listings = createListings(fetch);
  const first = listings.load('Main', 'x');
  listings.invalidate('Main', ['x']);
  asked[0].resolve({ items: [file('stale')] });
  await first;
  assert.equal(listings.peek('Main', 'x'), null);
  const second = listings.load('Main', 'x');
  listings.clear();
  asked[1].resolve({ items: [file('private')] });
  await second;
  assert.equal(listings.peek('Main', 'x'), null);
});

test('a folder that is gone or forbidden is forgotten, but not when offline', async () => {
  const { createListings } = await load();
  let answer = async () => ({ items: [file('a')] });
  const listings = createListings((p) => answer(p));
  await listings.load('Main', 'x');
  const fail = (status) => async () => { throw Object.assign(new Error('no'), { status }); };
  answer = fail(0);
  await assert.rejects(listings.load('Main', 'x'));
  assert.ok(listings.peek('Main', 'x'));
  answer = fail(403);
  await assert.rejects(listings.load('Main', 'x'));
  assert.equal(listings.peek('Main', 'x'), null);
});

test('the oldest listings are dropped past the limit; hovers are limited', async () => {
  const { createListings } = await load();
  const small = createListings(async () => ({ items: [] }), { max: 2 });
  for (const p of ['a', 'b', 'c']) await small.load('Main', p);
  assert.equal(small.peek('Main', 'a'), null);
  assert.ok(small.peek('Main', 'c'));
  const { asked, fetch } = nas();
  const listings = createListings(fetch);
  for (const p of ['a', 'b', 'c', 'd']) listings.prefetch('Main', p);
  assert.equal(asked.length, 2);
});

test('an answer from another share is not kept', async () => {
  const { createListings } = await load();
  const listings = createListings(async (p) => ({ path: p, share: 'Other', items: [file('a')] }));
  await listings.load('Main', 'x');
  assert.equal(listings.peek('Main', 'x'), null);
});
