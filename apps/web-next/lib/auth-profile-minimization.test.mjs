import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import ts from "typescript";

const source = readFileSync(new URL("./auth-client.ts", import.meta.url), "utf8");
const output = ts.transpileModule(source, {
  compilerOptions: { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2022 }
}).outputText.replace(
  'import("@/lib/customer-profile-client")',
  'Promise.resolve({ fetchCustomerProfile: globalThis.mockProfileFetch })'
).replace(
  'import { getApiBaseUrl } from "@/lib/api";',
  'const getApiBaseUrl = () => "https://api.example.test";'
);
const auth = await import(`data:text/javascript;base64,${Buffer.from(output).toString("base64")}`);
const local = new Map();
const session = new Map();
const storage = (map) => ({
  getItem: (key) => map.get(key) ?? null,
  setItem: (key, value) => map.set(key, value),
  removeItem: (key) => map.delete(key)
});
globalThis.window = {
  localStorage: storage(local),
  sessionStorage: storage(session),
  dispatchEvent: () => {}
};

test("legacy profile is reduced without authorizing its Bearer token", () => {
  local.set(auth.CUSTOMER_TOKEN_STORAGE_KEY, "token-a");
  local.set(auth.CUSTOMER_USER_STORAGE_KEY, JSON.stringify({
    id: 1, firstname: "Ana", email: "ana@example.test", billing_address: "Private"
  }));
  assert.equal(auth.getStoredUser().id, 1);
  assert.deepEqual(JSON.parse(local.get(auth.CUSTOMER_USER_STORAGE_KEY)), { id: 1, firstname: "Ana" });
  assert.equal(auth.getToken(), null);
  assert.equal(local.get(auth.CUSTOMER_TOKEN_STORAGE_KEY), "token-a");
});

test("profile requests are shared and stale account responses cannot be cached", async () => {
  globalThis.fetch = async () => Response.json({
    authenticated: true, user: { id: 1, firstname: "Ana" }, csrf_token: "csrf-ana"
  });
  await auth.saveSession({ id: 1, firstname: "Ana" });
  const tokenA = auth.getToken();
  let resolveFirst;
  let requests = 0;
  globalThis.mockProfileFetch = () => {
    requests += 1;
    return new Promise((resolve) => { resolveFirst = resolve; });
  };
  const first = auth.loadCustomerProfile(tokenA);
  const second = auth.loadCustomerProfile(tokenA);
  assert.equal(first, second);
  await Promise.resolve();
  assert.equal(requests, 1);
  session.set("mw_checkout_customer_details", "personal draft");
  globalThis.fetch = async () => Response.json({
    authenticated: true, user: { id: 2, firstname: "Bea" }, csrf_token: "csrf-bea"
  });
  await auth.saveSession({ id: 2, firstname: "Bea", email: "bea@example.test" });
  resolveFirst({ id: 1, firstname: "Ana", email: "ana@example.test" });
  await assert.rejects(first, /sesión ha cambiado/);
  assert.equal(auth.getStoredUser().id, 2);
  assert.equal(session.has("mw_checkout_customer_details"), false);
  assert.deepEqual(JSON.parse(local.get(auth.CUSTOMER_USER_STORAGE_KEY)), { id: 2, firstname: "Bea" });
  assert.equal(local.has(auth.CUSTOMER_TOKEN_STORAGE_KEY), false);
  assert.match(auth.getToken(), /^cookie:/);
});

test("logout removes personal draft but preserves payment recovery identifiers", () => {
  session.set("mw_checkout_customer_details", "personal draft");
  session.set("lastCheckoutToken", "synthetic-payment-id");
  auth.clearSession();
  assert.equal(session.has("mw_checkout_customer_details"), false);
  assert.equal(session.get("lastCheckoutToken"), "synthetic-payment-id");
  assert.equal(auth.getToken(), null);
});

test("cart steps remount when another tab changes the active token", () => {
  const hook = readFileSync(new URL("../hooks/useAuthSession.ts", import.meta.url), "utf8");
  const flow = readFileSync(new URL("../components/cart/CartFlow.tsx", import.meta.url), "utf8");
  assert.match(hook, /event\.key === CUSTOMER_TOKEN_STORAGE_KEY/);
  assert.match(flow, /const \{ token \} = useAuthSession\(\)/);
  assert.match(flow, /<CartDetailsStep key=\{token \?\? "anonymous"\}/);
  assert.match(flow, /<CartPaymentStep key=\{token \?\? "anonymous"\}/);
});
