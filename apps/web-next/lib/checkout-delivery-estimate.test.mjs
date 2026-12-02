import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { test } from "node:test";
import { sameDeliveryEstimate } from "./checkout-delivery-estimate.ts";

const root = new URL("../", import.meta.url);

test("server interval and assigned day must match before payment", () => {
  const estimate = {
    start_date: "2026-12-10", end_date: "2026-12-15",
    automatic_delivery_at: "2026-12-14", is_active: true
  };
  assert.equal(sameDeliveryEstimate(estimate, { ...estimate }), true);
  assert.equal(sameDeliveryEstimate(estimate, { ...estimate, automatic_delivery_at: "2026-12-15" }), false);
  assert.equal(sameDeliveryEstimate(estimate, null), false);
  assert.equal(sameDeliveryEstimate({ ...estimate, automatic_delivery_at: undefined }, estimate), false);
});

test("payment clients compare the server snapshot before confirmation", async () => {
  const [stripe, paypal, payment] = await Promise.all([
    readFile(new URL("components/cart/StripePaymentForm.tsx", root), "utf8"),
    readFile(new URL("components/cart/PayPalPaymentForm.tsx", root), "utf8"),
    readFile(new URL("components/cart/CartPaymentStep.tsx", root), "utf8")
  ]);
  assert.match(stripe, /sameDeliveryEstimate\(deliveryEstimate, paymentIntentResponse\.delivery_estimate\)/);
  assert.match(stripe, /return;\s*}\s*if \(!paymentIntentResponse\.clientSecret/);
  assert.match(paypal, /sameDeliveryEstimate\(deliveryEstimate, paypalOrder\.delivery_estimate\)/);
  assert.match(paypal, /throw new Error\("DELIVERY_ESTIMATE_CHANGED"\)/);
  assert.match(payment, /getCartDeliveryEstimate\(token\)/);
  assert.match(payment, /setStatus\("error"\)/);
});
