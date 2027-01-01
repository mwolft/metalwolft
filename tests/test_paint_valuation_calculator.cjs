const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const fields = Object.fromEntries([
  ['valuation_input', 'container'], ['quantity_liters', '1.500'],
  ['capacity_choice', '0.750'], ['custom_capacity_liters', ''],
  ['container_price', '12.30'], ['total_cost', ''],
].map(([name, value]) => [name, { value, required: false }]));
const nodes = Object.fromEntries([
  '[data-valuation-container]', '[data-valuation-direct]', '[data-custom-capacity]',
  '[data-unit-cost]', '[data-total-cost]', 'button[type="submit"]',
].map((selector) => [selector, { hidden: false, textContent: '', disabled: false }]));
const listeners = {};
const form = {
  elements: { namedItem: (name) => fields[name] },
  dataset: {},
  querySelector: (selector) => nodes[selector],
  addEventListener: (event, handler) => { listeners[event] = handler; },
};
const document = {
  querySelector: () => form,
  querySelectorAll: () => [form],
};
const source = fs.readFileSync(path.join(__dirname, '../src/static/admin/paint_valuation.js'), 'utf8');
vm.runInNewContext(source, { document, BigInt, Number, RegExp });

assert.match(nodes['[data-unit-cost]'].textContent, /16,40 €/);
assert.match(nodes['[data-total-cost]'].textContent, /24,60 €/);
assert.equal(nodes['[data-valuation-direct]'].hidden, true);

fields.capacity_choice.value = 'other';
fields.custom_capacity_liters.value = '2.500';
fields.container_price.value = '10.00';
fields.quantity_liters.value = '0.500';
listeners.change();
assert.match(nodes['[data-unit-cost]'].textContent, /4,00 €/);
assert.match(nodes['[data-total-cost]'].textContent, /2,00 €/);
assert.equal(nodes['[data-custom-capacity]'].hidden, false);

fields.valuation_input.value = 'direct';
fields.total_cost.value = '7.25';
listeners.change();
assert.equal(nodes['[data-valuation-container]'].hidden, true);
assert.equal(fields.total_cost.required, true);
assert.match(nodes['[data-total-cost]'].textContent, /7,25 €/);

console.log('PASS: paint valuation calculator preview and modes');
