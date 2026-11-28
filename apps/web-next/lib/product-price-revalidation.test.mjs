import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';

const api = readFileSync(new URL('./api.ts', import.meta.url), 'utf8');
const route = readFileSync(new URL('../app/api/internal/revalidate-product-prices/route.ts', import.meta.url), 'utf8');

test('product and category fetches retain TTL and share a selective tag', () => {
  assert.match(api, /PRODUCT_REVALIDATE_SECONDS = 300/);
  assert.equal((api.match(/tags: \[PRODUCT_PRICE_CACHE_TAG\]/g) || []).length, 2);
  assert.match(route, /isAuthorizedDeliveryRevalidation\(supplied, configured\)/);
  assert.match(route, /revalidateTag\(PRODUCT_PRICE_CACHE_TAG\)/);
  assert.doesNotMatch(route, /revalidatePath\(|revalidateTag\(DELIVERY_ESTIMATE_CACHE_TAG\)/);
});
