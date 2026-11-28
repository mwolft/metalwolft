import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import { runInNewContext } from 'node:vm';

const script = readFileSync(new URL('../src/static/js/admin_product_prices.js', import.meta.url), 'utf8');

function node() {
  return { disabled: false, textContent: '',
    addEventListener(name, handler) { this[name] = handler; } };
}

test('editing is explicit, cancel restores values, and a batch is sent once', async () => {
  const inputs = ['100.00', '120.00'].map((value) => ({ value, defaultValue: value,
    validity: { valid: true }, addEventListener(name, handler) { this[name] = handler; } }));
  const rows = inputs.map((input, index) => ({
    dataset: { productId: String(index + 1), original: String(index ? 120 : 100) },
    querySelector: () => input, classList: { toggle() {} }
  }));
  const root = { dataset: { csrf: 'csrf-token' }, querySelectorAll: () => rows };
  const nodes = new Map([
    ['product-prices', root], ['product-prices-save', node()],
    ['product-prices-cancel', node()], ['product-prices-count', node()],
    ['product-prices-message', node()]
  ]);
  const requests = [];
  const fetch = async (url, options) => {
    requests.push({ url, options });
    return { ok: true, json: async () => ({ saved: 2, cache_revalidated: false }) };
  };
  runInNewContext(script, { document: { getElementById: id => nodes.get(id) },
    window: { location: { pathname: '/admin/productprices/' } }, fetch, JSON, Number });
  assert.equal(nodes.get('product-prices-save').disabled, true);
  inputs[0].value = '110.00';
  inputs[0].input();
  assert.equal(nodes.get('product-prices-count').textContent, '1 tarifa pendiente');
  assert.equal(requests.length, 0);
  nodes.get('product-prices-cancel').click();
  assert.equal(inputs[0].value, '100.00');
  inputs[0].value = '110.00';
  inputs[1].value = '125.50';
  inputs[0].input();
  inputs[1].input();
  await nodes.get('product-prices-save').click();
  assert.equal(requests.length, 1);
  assert.equal(requests[0].options.headers['X-CSRF-Token'], 'csrf-token');
  assert.deepEqual(JSON.parse(requests[0].options.body).changes.map(({ id, price }) => [id, price]),
    [[1, '110.00'], [2, '125.50']]);
  assert.match(nodes.get('product-prices-message').textContent, /actualización de la web está pendiente/);
  assert.equal(nodes.get('product-prices-save').disabled, true);
});

test('other admin pages do not initialize price editing', () => {
  runInNewContext(script, { document: { getElementById: () => null } });
});
