import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import ts from "typescript";

const source = readFileSync(new URL("./checkout-recovery.ts", import.meta.url), "utf8")
  .replace('import { getStoredUser, getToken } from "@/lib/auth-client";',
    'const getStoredUser = () => globalThis.testUser; const getToken = () => globalThis.testToken;');
const output = ts.transpileModule(source, {
  compilerOptions: { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2022 }
}).outputText;
const recovery = await import(`data:text/javascript;base64,${Buffer.from(output).toString("base64")}`);
const storage = new Map();
globalThis.window = { sessionStorage: {
  getItem: (key) => storage.get(key) ?? null,
  setItem: (key, value) => storage.set(key, value),
  removeItem: (key) => storage.delete(key)
} };

test("payment recovery belongs to its original account across logout and account switches", () => {
  globalThis.testUser = { id: 101 };
  globalThis.testToken = "token-a";
  recovery.saveCheckoutRecoveryIdentifiers("checkout-a", "intent-a");
  assert.deepEqual(recovery.loadCheckoutRecoveryIdentifiers(), {
    checkoutToken: "checkout-a", paymentIntentId: "intent-a"
  });

  globalThis.testUser = null;
  globalThis.testToken = null;
  assert.equal(recovery.loadCheckoutRecoveryIdentifiers().checkoutToken, "checkout-a");

  globalThis.testUser = { id: 202 };
  globalThis.testToken = "token-b";
  assert.deepEqual(recovery.loadCheckoutRecoveryIdentifiers(), {
    checkoutToken: null, paymentIntentId: null
  });
  recovery.saveCheckoutRecoveryIdentifiers("checkout-b");
  assert.equal(recovery.loadCheckoutRecoveryIdentifiers().checkoutToken, "checkout-b");

  globalThis.testUser = { id: 101 };
  globalThis.testToken = "token-a-new";
  assert.deepEqual(recovery.loadCheckoutRecoveryIdentifiers(), {
    checkoutToken: "checkout-a", paymentIntentId: "intent-a"
  });
  recovery.saveCheckoutRecoveryIdentifiers("checkout-a-next");
  assert.deepEqual(recovery.loadCheckoutRecoveryIdentifiers(), {
    checkoutToken: "checkout-a-next", paymentIntentId: null
  });
});

test("unowned legacy identifiers are not claimed by another account", () => {
  storage.set("lastCheckoutToken", "legacy-unknown-owner");
  globalThis.testUser = { id: 303 };
  globalThis.testToken = "token-c";
  assert.deepEqual(recovery.loadCheckoutRecoveryIdentifiers(), {
    checkoutToken: null, paymentIntentId: null
  });
});
