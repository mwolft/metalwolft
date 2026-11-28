import assert from "node:assert/strict";
import { isAuthorizedDeliveryRevalidation } from "./delivery-revalidation-auth.ts";

const secret = "a".repeat(32);
assert.equal(isAuthorizedDeliveryRevalidation(secret, secret), true);
assert.equal(isAuthorizedDeliveryRevalidation("b".repeat(32), secret), false);
assert.equal(isAuthorizedDeliveryRevalidation(secret.slice(1), secret), false);
assert.equal(isAuthorizedDeliveryRevalidation(null, secret), false);
assert.equal(isAuthorizedDeliveryRevalidation(secret, undefined), false);
assert.equal(isAuthorizedDeliveryRevalidation("short", "short"), false);
