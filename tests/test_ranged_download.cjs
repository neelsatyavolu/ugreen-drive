const { test, afterEach } = require('node:test');
const assert = require('node:assert/strict');

const loadApi = () => import('../app/static/api.js');
const realFetch = globalThis.fetch;
afterEach(() => {
  globalThis.fetch = realFetch;
});

const SIZE = 20 * 1024 * 1024; // above the ranged-download threshold
const fileBytes = (start, end) => {
  const out = new Uint8Array(end - start + 1);
  for (let i = 0; i < out.length; i += 1) out[i] = (start + i) % 251;
  return out;
};

/** A Drive that serves ranges; `etagFor(start)` picks each range's ETag. */
function fakeDrive(etagFor) {
  const calls = [];
  globalThis.fetch = async (url, init = {}) => {
    calls.push({ url, credentials: init.credentials });
    if (url === '/api/transfer-token') return new Response(JSON.stringify({ token: 'ift_t', expires_in: 900 }));
    const [, a, b] = /bytes=(\d+)-(\d+)/.exec(new Headers(init.headers).get('Range'));
    const start = Number(a);
    const end = Number(b);
    return new Response(fileBytes(start, end), {
      status: 206,
      headers: { 'Content-Range': `bytes ${start}-${end}/${SIZE}`, ETag: etagFor(start) },
    });
  };
  return calls;
}

function fakeWriter() {
  const file = new Uint8Array(SIZE);
  let pos = 0;
  const w = {
    file,
    aborted: false,
    closed: false,
    seek: async (p) => { pos = p; },
    write: async (data) => { file.set(data, pos); pos += data.byteLength; },
    truncate: async () => {},
    close: async () => { w.closed = true; },
    abort: async () => { w.aborted = true; },
  };
  return w;
}

const start = async (writer) => {
  const { downloadTransfer } = await loadApi();
  return downloadTransfer('/api/download?path=clip.mov', {
    filename: 'clip.mov',
    parallel: true,
    size: SIZE,
    saveHandlePromise: Promise.resolve({ createWritable: async () => writer }),
  }).promise;
};

test('ranges over both connections assemble the exact file', async (t) => {
  // The second connection is only used over https (through Cloudflare).
  globalThis.location = { protocol: 'https:' };
  t.after(() => { delete globalThis.location; });
  const calls = fakeDrive(() => '"v1"');
  const writer = fakeWriter();
  const result = await start(writer);
  assert.equal(result.size, SIZE);
  assert.equal(writer.closed, true);
  assert.deepEqual(writer.file, fileBytes(0, SIZE - 1));
  const ranges = calls.filter((c) => c.url.startsWith('/api/download'));
  assert.ok(ranges.some((c) => c.credentials === 'omit'), 'some ranges use the second connection');
  assert.ok(ranges.some((c) => c.credentials === 'same-origin'));
});

test('a range from another version of the file aborts the download', async () => {
  fakeDrive((rangeStart) => (rangeStart > 0 && rangeStart < SIZE / 2 ? '"v2"' : '"v1"'));
  const writer = fakeWriter();
  await assert.rejects(start(writer), { status: 409 });
  assert.equal(writer.closed, false, 'a mixed file is never saved');
  assert.equal(writer.aborted, true);
});
