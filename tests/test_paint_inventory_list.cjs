const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

function control(dataset = {}) {
  const handlers = {};
  return {
    dataset,
    handlers,
    attributes: {},
    addEventListener(event, handler) { handlers[event] = handler; },
    setAttribute(name, value) { this.attributes[name] = value; },
  };
}

function card(id, name, stock, category, spray, search) {
  const button = control();
  const icon = { className: "glyphicon glyphicon-star-empty" };
  button.querySelector = () => icon;
  return {
    dataset: { id, name, stock, category, spray, search },
    hidden: false,
    button,
    querySelector: () => button,
  };
}

const cards = [
  card("1", "Gris", "2.000", "esmalte", "false", "Marca Gris Satinado"),
  card("2", "Imprimación Mate", "0.000", "imprimacion", "true", "Marca Imprimación RAL 7016 Mate"),
  card("3", "Azul", "1.000", "esmalte", "false", "Marca Azul Brillo"),
];
const filters = ["all", "favorites", "primer", "enamel", "spray"].map((value) => control({ filter: value }));
const list = {
  children: [],
  querySelectorAll: () => cards,
  appendChild(item) {
    this.children = this.children.filter((entry) => entry !== item);
    this.children.push(item);
  },
};
const search = control();
search.value = "";
const sort = control();
sort.value = "favorites";
const count = { textContent: "" };
const empty = { hidden: true };
const saved = new Map([["mw_paint_inventory_favorites_v1", '["3"]']]);
const localStorage = {
  getItem: (key) => saved.get(key),
  setItem: (key, value) => saved.set(key, value),
};
let ready;
const document = {
  addEventListener: (_, handler) => { ready = handler; },
  getElementById(id) {
    return {
      "paint-inventory-list": list,
      "paint-inventory-search": search,
      "paint-inventory-sort": sort,
      "paint-inventory-results": count,
      "paint-inventory-empty": empty,
    }[id];
  },
  querySelectorAll: () => filters,
};
const source = fs.readFileSync(path.join(__dirname, "../src/static/admin/paint_inventory_list.js"), "utf8");
vm.runInNewContext(source, { document, localStorage, Intl });
ready();
assert.deepEqual(list.children.map((item) => item.dataset.id), ["3", "1", "2"]);
assert.equal(cards[2].button.attributes["aria-pressed"], "true");

filters[4].handlers.click();
assert.deepEqual(cards.filter((item) => !item.hidden).map((item) => item.dataset.id), ["2"]);
filters[2].handlers.click();
assert.deepEqual(cards.filter((item) => !item.hidden).map((item) => item.dataset.id), ["2"]);
filters[1].handlers.click();
assert.deepEqual(cards.filter((item) => !item.hidden).map((item) => item.dataset.id), ["3"]);
cards[1].button.handlers.click();
assert.deepEqual(JSON.parse(saved.get("mw_paint_inventory_favorites_v1")), ["3", "2"]);
assert.equal(cards[1].button.attributes["aria-pressed"], "true");

filters[0].handlers.click();
search.value = "ral 7016";
search.handlers.input();
assert.deepEqual(cards.filter((item) => !item.hidden).map((item) => item.dataset.id), ["2"]);
search.value = "";
search.handlers.input();
sort.value = "stock";
sort.handlers.change();
assert.deepEqual(list.children.map((item) => item.dataset.id), ["2", "3", "1"]);
sort.value = "name";
sort.handlers.change();
assert.deepEqual(list.children.map((item) => item.dataset.id), ["3", "1", "2"]);
assert.equal(count.textContent, "3 pinturas");
assert.equal(empty.hidden, true);
console.log("PASS: favorites, filters, search and sorting");
