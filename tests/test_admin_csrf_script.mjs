import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { runInNewContext } from "node:vm";
import test from "node:test";

const source = readFileSync(new URL("../src/static/admin/admin_csrf.js", import.meta.url), "utf8");

function prepare() {
  const listeners = {};
  let prefilter;
  const context = {
    document: {
      querySelector: () => ({ content: "synthetic-token" }),
      addEventListener: (name, listener) => { listeners[name] = listener; },
      createElement: () => ({}),
    },
    window: { location: { origin: "https://admin.example.test", href: "https://admin.example.test/admin/" } },
    jQuery: { ajaxPrefilter: (handler) => { prefilter = handler; } },
    URL,
  };
  runInNewContext(source, context);
  return { listeners, prefilter };
}

test("injects the shared token into admin forms only", () => {
  const { listeners } = prepare();
  const appended = [];
  const form = {
    method: "POST",
    action: "https://admin.example.test/admin/orders/issue-invoice/1",
    querySelector: () => null,
    appendChild: (element) => appended.push(element),
  };
  listeners.submit({ target: form });
  assert.equal(appended.length, 1);
  assert.equal(appended[0].name, "csrf_token");
  assert.equal(appended[0].value, "synthetic-token");
  form.action = "https://admin.example.test/api/checkout/quote";
  listeners.submit({ target: form });
  assert.equal(appended.length, 1);
});

test("adds token header to admin AJAX writes without touching checkout", () => {
  const { prefilter } = prepare();
  const headers = {};
  const xhr = { setRequestHeader: (name, value) => { headers[name] = value; } };
  prefilter({ url: "/admin/productprices/", type: "POST" }, {}, xhr);
  assert.equal(headers["X-CSRF-Token"], "synthetic-token");
  prefilter({ url: "/api/checkout/quote", type: "POST" }, {}, xhr);
  assert.deepEqual(Object.keys(headers), ["X-CSRF-Token"]);
});
