import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import { runInNewContext } from 'node:vm';

const script = readFileSync(new URL('../src/static/js/admin_delivery_estimate.js', import.meta.url), 'utf8');

function element(dataset = {}) {
  return {
    dataset, disabled: false, hidden: false, children: [],
    addEventListener(name, listener) { this[name] = listener; },
    append(...children) { this.children.push(...children); },
    replaceChildren(...children) { this.children = children; }
  };
}

const initial = {
  estimate: { start_date: '2026-11-10', end_date: '2026-11-14' },
  months: [
    { year: 2026, month: 11, weeks: [[null, { day: 10, iso: '2026-11-10', in_range: true }]] },
    { year: 2026, month: 12, weeks: [[{ day: 1, iso: '2026-12-01' }]] }
  ]
};

test('quick controls preview without saving, reset, then persist explicitly', async () => {
  const nodes = new Map();
  for (const id of ['admin-delivery-base', 'admin-delivery-range', 'admin-delivery-summary',
    'admin-delivery-message', 'admin-delivery-months', 'admin-delivery-save',
    'admin-delivery-reset', 'admin-delivery-prev', 'admin-delivery-next', 'admin-delivery-jump']) {
    nodes.set(id, element());
  }
  const increase = element({ adjust: 'base:1' });
  const root = element({ base: '15', range: '4', initial: JSON.stringify(initial),
    previewUrl: '/admin/delivery-estimate/preview', saveUrl: '/admin/delivery-estimate/save', csrf: 'test-token' });
  root.querySelectorAll = () => [increase];
  nodes.set('admin-delivery-widget', root);
  const requests = [];
  const fetch = async (url, options = {}) => {
    requests.push({ url: String(url), options });
    if (options.method === 'POST') {
      return { ok: true, json: async () => ({ saved: true, preview: initial }) };
    }
    return { ok: true, json: async () => initial };
  };
  runInNewContext(script, { document: {
    getElementById: id => nodes.get(id) || null,
    createElement: () => element()
  }, fetch, Intl, Date, URLSearchParams, JSON, Number, String, Math });
  assert.equal(nodes.get('admin-delivery-save').disabled, true);

  increase.click();
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(nodes.get('admin-delivery-base').textContent, '16');
  assert.equal(nodes.get('admin-delivery-save').disabled, false);
  assert.equal(requests.filter(request => request.options.method === 'POST').length, 0);

  nodes.get('admin-delivery-reset').click();
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(nodes.get('admin-delivery-base').textContent, '15');
  assert.equal(nodes.get('admin-delivery-save').disabled, true);

  increase.click();
  await new Promise(resolve => setImmediate(resolve));
  await nodes.get('admin-delivery-save').click();
  assert.equal(requests.filter(request => request.options.method === 'POST').length, 1);
  const posted = requests.find(request => request.options.method === 'POST');
  assert.equal(new URLSearchParams(posted.options.body).get('csrf_token'), 'test-token');
  assert.equal(new URLSearchParams(posted.options.body).get('delivery_days'), '16');
  assert.equal(nodes.get('admin-delivery-save').disabled, true);
});

test('other admin pages are unaffected', () => {
  runInNewContext(script, { document: { getElementById: () => null } });
});
