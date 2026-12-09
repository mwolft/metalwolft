import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import vm from "node:vm";

const require = createRequire(new URL("../package.json", import.meta.url));
const ts = require("typescript");
const source = readFileSync(new URL("./analytics.ts", import.meta.url), "utf8");
const code = ts.transpileModule(source, { compilerOptions: { module: ts.ModuleKind.CommonJS } }).outputText;

function environment(legacy) {
  const values = new Map(legacy ? [["cookiesConsent", legacy]] : []);
  const localStorage = {
    getItem: (key) => values.get(key) ?? null,
    setItem: (key, value) => values.set(key, value),
    removeItem: (key) => values.delete(key)
  };
  const events = [];
  const window = { localStorage, dispatchEvent: (event) => events.push(event.type) };
  const cjs = { exports: {} };
  vm.runInNewContext(code, { window, module: cjs, exports: cjs.exports, Event: class { constructor(type) { this.type = type; } } });
  return { api: cjs.exports, window, events, values };
}

for (const legacy of ["necessary", "essential"]) {
  const { api } = environment(legacy);
  assert.equal(api.getConsentPreferences().analytics, false);
  assert.equal(api.getConsentPreferences().advertising, false);
}
assert.equal(environment("all").api.getConsentPreferences(), null);
assert.equal(environment().api.getConsentPreferences(), null);

for (const [analytics, advertising] of [[false, false], [true, false], [false, true], [true, true]]) {
  const { api, window, values } = environment();
  assert.equal(api.pushGtmEvent({ event: "page_view" }), false);
  assert.equal(api.setConsentPreferences({ analytics, advertising }), true);
  assert.equal(api.getConsentPreferences().analytics, analytics);
  assert.equal(api.getConsentPreferences().advertising, advertising);
  const commands = window.dataLayer.filter((entry) => Object.prototype.toString.call(entry) === "[object Arguments]");
  assert.equal(commands[0][1], "default");
  assert.equal(commands[0][2].analytics_storage, "denied");
  assert.equal(commands[0][2].ad_storage, "denied");
  assert.equal(commands[1][1], "update");
  assert.equal(commands[1][2].analytics_storage, analytics ? "granted" : "denied");
  assert.equal(commands[1][2].ad_storage, advertising ? "granted" : "denied");
  assert.equal(commands[1][2].ad_user_data, advertising ? "granted" : "denied");
  assert.equal(commands[1][2].ad_personalization, advertising ? "granted" : "denied");
  for (const event of ["page_view", "calcular_precio", "purchase"]) {
    assert.equal(api.pushGtmEvent({ event }), analytics);
  }
  assert.equal(values.has("mw:consent:v2"), true);
  api.setConsentPreferences({ analytics: false, advertising: false });
  assert.equal(api.pushGtmEvent({ event: "purchase" }), false);
}
console.log("Consent states, migration, event gating and revocation passed");
