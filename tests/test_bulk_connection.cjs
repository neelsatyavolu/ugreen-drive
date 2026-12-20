const { test, afterEach } = require('node:test');
const assert = require('node:assert/strict');

const load = () => import('../app/static/bulk.js');

const realFetch = globalThis.fetch;
afterEach(() => {
  globalThis.fetch = realFetch;
});

const json = (status, body) => new Response(JSON.stringify(body), { status });

/** Records calls; `reply(url, init)` answers each one. */
function fakeFetch(reply) {
  const calls = [];
  globalThis.fetch = async (url, init = {}) => {
    calls.push({ url, init, auth: new Headers(init.headers || {}).get('Authorization') });
    return reply(url, init);
  };
  return calls;
}

const minted = (url) => url === '/api/transfer-token';
let serial = 0;
const tokenReply = () => json(200, { token: `ift_${(serial += 1)}`, expires_in: 900 });
const mints = (calls) => calls.filter((c) => minted(c.url)).length;

test('every other stream uses the second connection', async () => {
  const { usesSecondConnection } = await load();
  assert.deepEqual([0, 1, 2, 3].map((i) => usesSecondConnection(i, true)), [false, true, false, true]);
  // Plain http (home network): every stream stays on the cookie connection.
  assert.deepEqual([0, 1, 2, 3].map((i) => usesSecondConnection(i, false)), [false, false, false, false]);
});

test('the first connection is a plain cookie request and mints no token', async () => {
  const { newTransfer } = await load();
  const calls = fakeFetch(() => new Response('ok'));
  await newTransfer().fetch('/api/download?path=a', { cache: 'no-store' }, false);
  assert.equal(calls.length, 1);
  assert.equal(calls[0].init.credentials, 'same-origin');
  assert.equal(calls[0].auth, null);
});

test('the second connection omits cookies, sends the token and keeps other headers', async () => {
  const { newTransfer } = await load();
  const calls = fakeFetch((url) => (minted(url) ? tokenReply() : new Response('ok', { status: 206 })));
  const res = await newTransfer().fetch('/api/download?path=a', { headers: { Range: 'bytes=0-9' } }, true);
  assert.equal(res.status, 206);
  const piece = calls.find((c) => !minted(c.url));
  assert.equal(piece.init.credentials, 'omit');
  assert.match(piece.auth, /^Bearer ift_\d+$/);
  assert.equal(new Headers(piece.init.headers).get('Range'), 'bytes=0-9');
});

test('one transfer mints one token for all its pieces, even when they start together', async () => {
  const { newTransfer } = await load();
  const calls = fakeFetch((url) => (minted(url) ? tokenReply() : new Response('ok')));
  const transfer = newTransfer();
  await Promise.all([1, 2, 3, 4].map(() => transfer.fetch('/api/upload/chunk', { method: 'PUT' }, true)));
  await transfer.fetch('/api/upload/chunk', { method: 'PUT' }, true);
  assert.equal(mints(calls), 1);
});

test('separate transfers never share a token', async () => {
  // A tab that outlives a sign-out and a new sign-in must not reuse the old account's token.
  const { newTransfer } = await load();
  const calls = fakeFetch((url) => (minted(url) ? tokenReply() : new Response('ok')));
  await newTransfer().fetch('/api/download?path=a', {}, true);
  await newTransfer().fetch('/api/download?path=a', {}, true);
  assert.equal(mints(calls), 2);
  const used = calls.filter((c) => !minted(c.url)).map((c) => c.auth);
  assert.notEqual(used[0], used[1]);
});

test('a refused token is minted again once, then the piece uses the cookie connection', async () => {
  const { newTransfer } = await load();
  const calls = fakeFetch((url, init) => {
    if (minted(url)) return tokenReply();
    if (init.credentials === 'omit') return json(401, { detail: 'Transfer sign-in expired' });
    return new Response('ok');
  });
  const res = await newTransfer().fetch('/api/download?path=a', {}, true);
  assert.equal(res.status, 200);
  assert.equal(mints(calls), 2);
  assert.equal(calls.at(-1).init.credentials, 'same-origin');
  assert.equal(calls.at(-1).auth, null);
});

test('a token that expired mid-transfer is replaced and the piece still goes second', async () => {
  const { newTransfer } = await load();
  let refuse = true;
  const calls = fakeFetch((url, init) => {
    if (minted(url)) return tokenReply();
    if (init.credentials === 'omit' && refuse) {
      refuse = false;
      return json(401, {});
    }
    return new Response('ok');
  });
  await newTransfer().fetch('/api/download?path=a', {}, true);
  assert.equal(calls.at(-1).init.credentials, 'omit');
  assert.equal(mints(calls), 2);
});

test('with no token from the Drive, the piece uses the cookie connection', async () => {
  const { newTransfer } = await load();
  const calls = fakeFetch((url) => (minted(url) ? json(404, { detail: 'Not Found' }) : new Response('ok')));
  await newTransfer().fetch('/api/download?path=a', {}, true);
  assert.equal(calls.at(-1).init.credentials, 'same-origin');
  assert.equal(calls.at(-1).auth, null);
});

test('a malformed token is not used', async () => {
  const { newTransfer } = await load();
  const calls = fakeFetch((url) => (minted(url) ? json(200, { token: 'ifd_cli', expires_in: 900 }) : new Response('ok')));
  await newTransfer().fetch('/api/download?path=a', {}, true);
  assert.equal(calls.at(-1).auth, null);
});

test('a token close to expiry is replaced before use', async () => {
  const { newTransfer } = await load();
  const calls = fakeFetch((url) => (minted(url) ? json(200, { token: 'ift_short', expires_in: 30 }) : new Response('ok')));
  const transfer = newTransfer();
  await transfer.fetch('/api/download?path=a', {}, true);
  await transfer.fetch('/api/download?path=a', {}, true);
  assert.equal(mints(calls), 2);
});

test('cancelling a piece stops it at once even while the token is still being minted', async () => {
  const { newTransfer } = await load();
  fakeFetch((url) => (minted(url) ? new Promise(() => {}) : new Response('ok')));
  const controller = new AbortController();
  const piece = newTransfer().fetch('/api/download?path=a', { signal: controller.signal }, true);
  controller.abort();
  await assert.rejects(piece, { name: 'AbortError' });
});

test('a mint that never answers gives up and the piece uses the cookie connection', async (t) => {
  t.mock.timers.enable({ apis: ['setTimeout'] });
  const { newTransfer } = await load();
  const calls = fakeFetch((url, init) =>
    minted(url)
      ? new Promise((_, reject) => init.signal.addEventListener('abort', () => reject(new DOMException('x', 'AbortError'))))
      : new Response('ok'));
  const piece = newTransfer().fetch('/api/download?path=a', {}, true);
  await Promise.resolve();
  t.mock.timers.tick(10 * 1000);
  const res = await piece;
  assert.equal(res.status, 200);
  assert.equal(calls.at(-1).init.credentials, 'same-origin');
});

test('after a failed mint the rest of the transfer stops trying', async () => {
  const { newTransfer } = await load();
  const calls = fakeFetch((url) => (minted(url) ? json(503, {}) : new Response('ok')));
  const transfer = newTransfer();
  for (let i = 0; i < 3; i += 1) await transfer.fetch('/api/upload/chunk', { method: 'PUT' }, true);
  assert.equal(mints(calls), 1);
});
