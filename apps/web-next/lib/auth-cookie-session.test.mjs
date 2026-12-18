import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import ts from "typescript";

const source = readFileSync(new URL("./auth-client.ts", import.meta.url), "utf8");
const output = ts.transpileModule(source, {
  compilerOptions: { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2022 }
}).outputText.replace(
  'import { getApiBaseUrl } from "@/lib/api";',
  'const getApiBaseUrl = () => "https://api.example.test";'
).replace(
  'import("@/lib/customer-profile-client")',
  'Promise.resolve({ fetchCustomerProfile: globalThis.mockProfileFetch })'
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

function cookieSession(id, firstname, csrf = `csrf-${id}`) {
  return Response.json({ authenticated: true, user: { id, firstname }, csrf_token: csrf });
}

test("legacy JWT is removed only after cookie confirmation without deleting same-owner draft", async () => {
  auth.clearSession();
  local.set(auth.CUSTOMER_TOKEN_STORAGE_KEY, "legacy-a");
  local.set(auth.CUSTOMER_USER_STORAGE_KEY, JSON.stringify({ id: 1, firstname: "Ana" }));
  session.set("mw_checkout_customer_details", "draft-a");
  const calls = [];
  globalThis.fetch = async (url, init) => {
    calls.push({ url, init });
    return url.endsWith("/exchange") ? cookieSession(1, "Ana") : cookieSession(1, "Ana");
  };
  assert.equal((await auth.restoreSession()).id, 1);
  assert.equal(local.has(auth.CUSTOMER_TOKEN_STORAGE_KEY), false);
  assert.match(auth.getToken(), /^cookie:/);
  assert.equal(session.get("mw_checkout_customer_details"), "draft-a");
  assert.equal(calls.filter(({ url }) => url.endsWith("/exchange")).length, 1);
  assert.equal(calls[0].init.headers.Authorization, "Bearer legacy-a");
  assert.equal(calls[0].init.credentials, "include");

  const token = auth.getToken();
  let write;
  globalThis.fetch = async (_url, init) => {
    write = init;
    return Response.json({ ok: true });
  };
  await auth.authenticatedFetch("https://api.example.test/api/cart", token, { method: "POST" });
  assert.equal(write.credentials, "include");
  assert.equal(write.headers.get("X-CSRF-TOKEN"), "csrf-1");
  assert.equal(write.headers.has("Authorization"), false);
});

test("rejected cookie confirmation retires the legacy JWT without deleting drafts", async () => {
  auth.clearSession();
  local.set(auth.CUSTOMER_TOKEN_STORAGE_KEY, "legacy-b");
  local.set(auth.CUSTOMER_USER_STORAGE_KEY, JSON.stringify({ id: 2, firstname: "Bea" }));
  session.set("mw_checkout_customer_details", "draft-b");
  globalThis.fetch = async (url) => url.endsWith("/exchange")
    ? new Response(null, { status: 401 }) : cookieSession(2, "Bea");
  assert.equal(await auth.restoreSession(), null);
  assert.equal(auth.getToken(), null);
  assert.equal(local.has(auth.CUSTOMER_TOKEN_STORAGE_KEY), false);
  assert.equal(session.get("mw_checkout_customer_details"), "draft-b");
});

test("transient exchange failure preserves legacy token but never authorizes ordinary requests", async () => {
  auth.clearSession();
  local.set(auth.CUSTOMER_TOKEN_STORAGE_KEY, "legacy-transient");
  local.set(auth.CUSTOMER_USER_STORAGE_KEY, JSON.stringify({ id: 2, firstname: "Bea" }));
  globalThis.fetch = async () => new Response(null, { status: 503 });
  assert.equal(await auth.restoreSession(), null);
  assert.equal(local.get(auth.CUSTOMER_TOKEN_STORAGE_KEY), "legacy-transient");
  assert.equal(auth.getToken(), null);
  await assert.rejects(auth.authenticatedFetch("https://api.example.test/api/cart", "legacy-transient"), /sesión/);
  globalThis.fetch = async () => cookieSession(2, "Bea");
  assert.equal((await auth.restoreSession()).id, 2);
  assert.equal(local.has(auth.CUSTOMER_TOKEN_STORAGE_KEY), false);
});

test("new login stores only a non-sensitive marker and logout clears the server cookie", async () => {
  auth.clearSession();
  session.set("payment-recovery-id", "synthetic-payment");
  let logoutHeaders;
  globalThis.fetch = async (url, init) => {
    if (url.endsWith("/logout")) {
      logoutHeaders = init;
      return Response.json({ authenticated: false });
    }
    return cookieSession(3, "Clara");
  };
  await auth.saveSession({ id: 3, firstname: "Clara", email: "clara@example.test" });
  assert.equal(local.has(auth.CUSTOMER_TOKEN_STORAGE_KEY), false);
  assert.deepEqual(JSON.parse(local.get(auth.CUSTOMER_USER_STORAGE_KEY)), { id: 3, firstname: "Clara" });
  await auth.logoutSession();
  assert.equal(logoutHeaders.credentials, "include");
  assert.equal(logoutHeaders.headers["X-CSRF-TOKEN"], "csrf-3");
  assert.equal(auth.getToken(), null);
  assert.equal(session.get("payment-recovery-id"), "synthetic-payment");
});

test("a delayed response from A cannot be returned or cached after B logs in", async () => {
  auth.clearSession();
  globalThis.fetch = async () => cookieSession(1, "Ana");
  await auth.saveSession({ id: 1, firstname: "Ana", email: "ana@example.test" });
  const tokenA = auth.getToken();
  let finishA;
  globalThis.fetch = async (url) => url.endsWith("/api/me")
    ? new Promise((resolve) => { finishA = resolve; }) : cookieSession(2, "Bea");
  const pending = auth.authenticatedFetch("https://api.example.test/api/me", tokenA);
  await auth.saveSession({ id: 2, firstname: "Bea", email: "bea@example.test" });
  finishA(Response.json({ id: 1, email: "ana@example.test" }));
  await assert.rejects(pending, /sesión ha cambiado/);
  assert.equal(auth.getStoredUser().id, 2);
  assert.equal(local.has(auth.CUSTOMER_TOKEN_STORAGE_KEY), false);
});
