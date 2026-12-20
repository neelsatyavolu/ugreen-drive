const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');

// Run: node --test tests/test_module_preload.cjs
// Every module app.js needs before boot runs is preloaded from index.html, so the
// browser fetches them all in the first round trip instead of discovering the
// second level only after app.js (and api.js) arrive.
const STATIC = path.resolve(__dirname, '../app/static');

function staticImports(file) {
  const src = fs.readFileSync(path.join(STATIC, file), 'utf8');
  const out = new Set();
  for (const m of src.matchAll(/^\s*(?:import|export)\b[^;]*?\bfrom\s+"\.\/([\w-]+\.js)\?v=[^"]+"/gms)) out.add(m[1]);
  for (const m of src.matchAll(/^import\s+"\.\/([\w-]+\.js)\?v=[^"]+"/gm)) out.add(m[1]);
  return out;
}

test('index.html preloads the whole static import graph of app.js', () => {
  const graph = new Set();
  const queue = ['app.js'];
  while (queue.length) {
    const f = queue.shift();
    if (graph.has(f)) continue;
    graph.add(f);
    for (const d of staticImports(f)) queue.push(d);
  }
  const html = fs.readFileSync(path.join(STATIC, 'index.html'), 'utf8');
  const preloaded = new Set([...html.matchAll(/rel="modulepreload" href="\/assets\/([\w-]+\.js)\?v=/g)].map((m) => m[1]));
  const missing = [...graph].filter((f) => !preloaded.has(f));
  assert.deepEqual(missing, [], `not preloaded: ${missing.join(', ')}`);
  assert.ok(graph.size >= 5);
});

test('preloads use the same cache key as the script tag', () => {
  const html = fs.readFileSync(path.join(STATIC, 'index.html'), 'utf8');
  const key = html.match(/src="\/assets\/app\.js\?v=([^"]+)"/)[1];
  for (const m of html.matchAll(/rel="modulepreload" href="\/assets\/[\w-]+\.js\?v=([^"]+)"/g)) {
    assert.equal(m[1], key);
  }
});
