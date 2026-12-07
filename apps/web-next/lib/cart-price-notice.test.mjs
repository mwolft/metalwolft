import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";

const [view, styles] = await Promise.all([
  readFile(new URL("../components/cart/CartView.tsx", import.meta.url), "utf8"),
  readFile(new URL("../app/globals.css", import.meta.url), "utf8")
]);

assert.match(view, /Hemos actualizado el precio de \{changedItems\.length === 1 \? "tu reja" : "tus rejas"\}/);
assert.match(view, /Tu carrito ya refleja el precio vigente/);
assert.match(view, /<del className="mw-cart-price-previous">\{formatCurrency\(item\.stored_unit_price \?\? item\.precio_total\)\} \/ unidad<\/del>/);
assert.match(view, /<button type="button" disabled=\{isBusy\} onClick=\{acknowledgePrices\}>Entendido<\/button>/);
assert.doesNotMatch(view, /Antes:.*Ahora:/);
assert.match(styles, /\.mw-cart-price-notice__icon\s*\{/);
assert.match(styles, /@media \(max-width: 600px\)\s*\{\s*\.mw-cart-price-notice\s*\{/);
console.log("Cart price notice presentation assertions passed");
