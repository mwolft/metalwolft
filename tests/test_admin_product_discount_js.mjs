import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { runInNewContext } from "node:vm";

const listeners = new Map();
const field = (value) => ({
  value,
  addEventListener(event, callback) { listeners.set(`${this.id}:${event}`, callback); }
});
const regular = field("317");
const sale = field("285.30");
const percentage = field("");
regular.id = "precio";
sale.id = "precio_rebajado";
percentage.id = "porcentaje_rebaja";
const fields = { precio: regular, precio_rebajado: sale, porcentaje_rebaja: percentage };
const document = {
  readyState: "complete",
  getElementById(id) { return fields[id]; }
};

runInNewContext(readFileSync(new URL("../src/static/js/admin_product_discount.js", import.meta.url), "utf8"), { document });
assert.equal(percentage.value, "10");

sale.value = "285.31";
listeners.get("precio_rebajado:input")();
assert.equal(percentage.value, "9");

sale.value = "";
listeners.get("precio_rebajado:input")();
assert.equal(percentage.value, "");

sale.value = "317";
listeners.get("precio_rebajado:input")();
assert.equal(percentage.value, "");

regular.value = "400";
listeners.get("precio:input")();
assert.equal(percentage.value, "20");
