const { test } = require('node:test');
const assert = require('node:assert/strict');
const { pathToFileURL } = require('node:url');

// Run: node --test tests/test_lan_boot_plan.cjs
const moduleUrl = pathToFileURL(require('node:path').resolve(__dirname, '../app/static/lan.js'));
const lan = { lan_prefer: true, lan_origin: 'http://192.168.1.50:8790/' };

test('a signed-out visitor is never probed, so the sign-in screen is not held up', async () => {
  const { lanBootPlan } = await import(moduleUrl);
  assert.equal(lanBootPlan({ ...lan, authenticated: false }), 'stay');
  assert.equal(lanBootPlan(null), 'stay');
});

test('a signed-in visitor on the public host is probed', async () => {
  const { lanBootPlan } = await import(moduleUrl);
  assert.equal(lanBootPlan({ ...lan, authenticated: true }), 'probe');
});

test('?lan=1 opens the LAN address without probing, signed in or not', async () => {
  const { lanBootPlan } = await import(moduleUrl);
  assert.equal(lanBootPlan({ ...lan, authenticated: false }, { forceLan: true }), 'go');
  assert.equal(lanBootPlan({ ...lan, authenticated: true }, { forceLan: true }), 'go');
});

test('nothing to do when already on the LAN or no LAN address is set', async () => {
  const { lanBootPlan } = await import(moduleUrl);
  assert.equal(lanBootPlan({ ...lan, authenticated: true }, { onLanHost: true }), 'stay');
  assert.equal(lanBootPlan({ ...lan, authenticated: true, via_lan: true }), 'stay');
  assert.equal(lanBootPlan({ authenticated: true, lan_prefer: true, lan_origin: '' }), 'stay');
  assert.equal(lanBootPlan({ ...lan, lan_prefer: false, authenticated: true }), 'stay');
});
