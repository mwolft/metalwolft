import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import { runInNewContext } from 'node:vm';

const script = readFileSync(new URL('../src/static/js/admin_delivery_estimate.js', import.meta.url), 'utf8');
const dashboard = readFileSync(new URL('../src/templates/admin/dashboard.html', import.meta.url), 'utf8');

function element(dataset = {}) {
  return {
    dataset, disabled: false, hidden: false, children: [],
    addEventListener(name, listener) { this[name] = listener; },
    setAttribute(name, value) { this[name] = value; },
    append(...children) { this.children.push(...children); },
    replaceChildren(...children) { this.children = children; }
  };
}

const initial = {
  estimate: { start_date: '2026-11-10', end_date: '2026-11-14' },
  months: [
    { year: 2026, month: 11, weeks: [[null, { day: 10, iso: '2026-11-10', in_range: true,
      commitment: { units: 7, orders: 3 } }]] },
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
  assert.equal(nodes.get('admin-delivery-summary').textContent, '10 – 14 de noviembre de 2026');
  const badge = nodes.get('admin-delivery-months').children[0].children[1].children[8].children[1];
  assert.equal(badge.textContent, '7');
  assert.equal(badge.title, '7 rejas · 3 pedidos');

  increase.click();
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(nodes.get('admin-delivery-base').textContent, '16');
  assert.equal(nodes.get('admin-delivery-save').disabled, false);
  assert.equal(nodes.get('admin-delivery-months').children[0].children[1].children[8].children[1].textContent, '7');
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
  nodes.get('admin-delivery-next').click();
  await new Promise(resolve => setImmediate(resolve));
  assert.match(requests.at(-1).url, /month_offset=1/);
});

test('cross-year interval has natural Spanish dates', () => {
  const nodes = new Map();
  for (const id of ['admin-delivery-base', 'admin-delivery-range', 'admin-delivery-summary',
    'admin-delivery-message', 'admin-delivery-months', 'admin-delivery-save',
    'admin-delivery-reset', 'admin-delivery-prev', 'admin-delivery-next', 'admin-delivery-jump']) {
    nodes.set(id, element());
  }
  const root = element({ base: '15', range: '4', initial: JSON.stringify({
    estimate: { start_date: '2026-12-29', end_date: '2027-01-02' },
    months: [{ year: 2026, month: 12, weeks: [] }, { year: 2027, month: 1, weeks: [] }]
  }) });
  root.querySelectorAll = () => [];
  nodes.set('admin-delivery-widget', root);
  runInNewContext(script, { document: {
    getElementById: id => nodes.get(id) || null,
    createElement: () => element()
  }, Intl, Date, URLSearchParams, JSON, Number, String, Math });
  assert.equal(nodes.get('admin-delivery-summary').textContent,
    '29 de diciembre de 2026 – 2 de enero de 2027');
});

test('one-, two-, and three-digit counters leave the day centered and navigation intact', () => {
  assert.match(dashboard, /admin-delivery__day--committed \{[^}]*align-items: center; display: flex; justify-content: center; position: relative; height: 26px;/);
  assert.match(dashboard, /admin-delivery__commitment \{[^}]*position: absolute; top: 1px; right: 1px;/);
  assert.doesNotMatch(dashboard, /admin-delivery__legend|Contador: rejas previstas/);
  assert.match(dashboard, /id="admin-delivery-prev"/);
  assert.match(dashboard, /id="admin-delivery-next"/);

  for (const units of [7, 42, 123]) {
    const nodes = new Map();
    for (const id of ['admin-delivery-base', 'admin-delivery-range', 'admin-delivery-summary',
      'admin-delivery-message', 'admin-delivery-months', 'admin-delivery-save',
      'admin-delivery-reset', 'admin-delivery-prev', 'admin-delivery-next', 'admin-delivery-jump']) {
      nodes.set(id, element());
    }
    const root = element({ base: '15', range: '4', initial: JSON.stringify({
      estimate: { start_date: '2026-11-10', end_date: '2026-11-14' },
      months: [{ year: 2026, month: 11, weeks: [[{
        day: 10, iso: '2026-11-10', commitment: { units, orders: 3 }
      }]] }, { year: 2026, month: 12, weeks: [] }]
    }) });
    root.querySelectorAll = () => [];
    nodes.set('admin-delivery-widget', root);
    runInNewContext(script, { document: {
      getElementById: id => nodes.get(id) || null,
      createElement: () => element()
    }, Intl, Date, URLSearchParams, JSON, Number, String, Math });
    const cell = nodes.get('admin-delivery-months').children[0].children[1].children[7];
    assert.match(cell.className, /admin-delivery__day--committed/);
    assert.equal(cell.children[0].textContent, '10');
    assert.equal(cell.children[1].textContent, String(units));
    assert.equal(cell.children[1].title, `${units} rejas · 3 pedidos`);
  }
});

test('other admin pages are unaffected', () => {
  runInNewContext(script, { document: { getElementById: () => null } });
});
