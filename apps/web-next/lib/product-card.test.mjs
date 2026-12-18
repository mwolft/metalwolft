import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";

const sources = Object.fromEntries(
  await Promise.all(
    [
      ["card", "../components/product/ProductCard.tsx"],
      ["image", "../components/product/ProductCardImage.tsx"],
      ["explicitCategory", "../app/rejas-para-ventanas/page.tsx"],
      ["dynamicCategory", "../app/[category_slug]/page.tsx"],
      ["catalogTypeNavigation", "../components/catalog/CatalogTypeNavigation.tsx"],
      ["editorialContent", "../lib/product-card-content.ts"],
      ["styles", "../app/globals.css"]
    ].map(async ([name, path]) => [name, await readFile(new URL(path, import.meta.url), "utf8")])
  )
);

assert.match(sources.card, /import { ProductCardImage }/);
assert.match(sources.card, /<ProductCardImage alt={productName} src={cardImages\[0\]\?\.src \?\? null} \/>/);
assert.match(sources.card, /product\.h1_seo \|\| product\.nombre/);
assert.match(sources.card, /product\.descripcion_seo\?\.trim\(\)/);
assert.match(sources.card, /const cardDescription = editorialDescription\?\.trim\(\)/);
assert.match(sources.card, /cardDescription \|\|\s*product\.descripcion_seo\?\.trim\(\)/);
assert.match(sources.card, /cardDescription \? " mw-product-card__description--microcopy" : ""/);
assert.match(sources.card, />\s*Ver modelo\s*</);
assert.match(sources.card, /isBestSeller\?: boolean/);
assert.match(sources.card, /isNewDesign\?: boolean/);
assert.match(sources.card, /isBestSeller = false/);
assert.match(sources.card, /isNewDesign = false/);
assert.match(sources.card, /bestSellerLabel = "Top ventas"/);
assert.match(sources.card, /label: bestSellerLabel/);
assert.match(sources.card, /label: "Nuevo diseño"/);
assert.match(sources.card, /label: "También abatible"/);
assert.match(sources.card, /label: "También para puerta"/);
assert.match(sources.card, /const variants: ProductVariant\[\] = versionLinks \?\? informationalVariants/);
assert.match(sources.card, /variant\.href \? \(/);
assert.match(sources.card, /href={variant\.href}/);
assert.match(sources.card, /className="mw-product-card__variant mw-product-card__variant--link"/);
assert.doesNotMatch(sources.card, /Disponible en versión abatible|Disponible en versión para puerta/);
assert.doesNotMatch(sources.card, /reja-fija-albany|product\.slug\s*===/);
assert.match(sources.card, /aria-label={accessibleLabel}/);
assert.match(sources.card, /badges\.length > 0 \?/);
assert.match(sources.card, /className="mw-product-card__badges"/);
assert.match(
  sources.card,
  /className=\{`mw-product-card__badge \$\{badge\.className\}`\}/
);
assert.match(sources.card, /function ProductVariantIcon\(\)/);
assert.match(sources.card, /className="mw-product-card__variant-icon"/);
assert.match(sources.card, /<ProductVariantIcon \/>/);
assert.equal((sources.card.match(/<Link\b/g) || []).length, 2);
assert.match(sources.card, /<\/Link>\s*{variants\.length > 0/);
assert.match(sources.card, /product\.precio_rebajado && product\.precio_rebajado > 0/);
assert.match(sources.card, /hasDiscount \? product\.precio_rebajado! : product\.precio/);
assert.match(sources.card, /product\.porcentaje_rebaja !== null && Number\.isFinite\(product\.porcentaje_rebaja\)/);
assert.match(sources.card, /Math\.floor\(product\.porcentaje_rebaja\)/);
assert.match(sources.card, /discountPercentage !== null && discountPercentage > 0[\s\S]*?: isBestSeller/);
assert.match(sources.card, /className: "mw-product-card__badge--discount"/);
assert.match(sources.card, /toLocaleString\("es-ES", \{ maximumFractionDigits: 2 \}\)/);
assert.match(sources.card, /formatCurrency\(currentPrice\)\} €\/m²/);
assert.match(sources.card, /formatCurrency\(product\.precio\)\} €\/m²/);
assert.match(sources.card, /<del className="mw-product-card__price-original"/);
assert.match(sources.card, /mw-product-card__price-current--discount/);
assert.match(sources.card, /IVA incluido/);
assert.ok(sources.card.indexOf('className="mw-product-card__description"') < sources.card.indexOf('className="mw-product-card__price"'));
assert.ok(sources.card.indexOf('className="mw-product-card__price"') < sources.card.indexOf('className="mw-product-card__variants"'));
assert.doesNotMatch(sources.card, /"use client"/);
assert.doesNotMatch(sources.card, /\bfetch\s*\(|\buseState\s*\(|\buseEffect\s*\(/);

assert.match(sources.image, /^"use client";/);
assert.match(sources.image, /import Image from "next\/image"/);
assert.match(sources.image, /if \(!src \|\| failed\)/);
assert.match(sources.image, /Imagen no disponible/);
assert.match(sources.image, /role="img"/);
assert.match(sources.image, /fill/);
assert.match(sources.image, /sizes={PRODUCT_IMAGE_SIZES}/);
assert.match(sources.image, /unoptimized={isAvifUrl\(src\)}/);
assert.match(sources.image, /onError=\{\(\) => setFailed\(true\)\}/);
assert.doesNotMatch(sources.image, /\bfetch\s*\(|\buseEffect\s*\(/);

for (const page of [sources.explicitCategory, sources.dynamicCategory]) {
  assert.match(page, /import { ProductCard } from "@\/components\/product\/ProductCard"/);
  assert.doesNotMatch(page, /<article className="mw-card"/);
}
assert.match(sources.explicitCategory, /<CatalogTypeFilter>/);
assert.match(sources.catalogTypeNavigation, /className="mw-product-grid"/);
assert.match(sources.dynamicCategory, /className="mw-product-grid"/);

assert.match(sources.dynamicCategory, /<ProductCard href={productHref} key={product\.id} product={product} \/>/);
assert.match(sources.explicitCategory, /isBestSeller={product\.es_mas_vendido}/);
assert.match(sources.explicitCategory, /isNewDesign={product\.es_nuevo_diseno}/);
assert.match(sources.explicitCategory, /getProductCardContent\(product\.slug\)/);
assert.match(sources.explicitCategory, /editorialDescription={cardContent\?\.description}/);
assert.match(sources.explicitCategory, /bestSellerLabel={cardContent\?\.bestSellerLabel}/);
assert.match(sources.explicitCategory, /versionLinks={getProductAlternativeLinks\(product\.slug\)}/);
assert.doesNotMatch(sources.dynamicCategory, /getProductCardContent|editorialDescription|bestSellerLabel/);
assert.equal((sources.editorialContent.match(/"reja-[^"]+": \{ description:/g) || []).length, 25);
assert.match(sources.editorialContent, /"reja-fija-albany": \{ description: "Líneas horizontales · Estilo moderno", bestSellerLabel: "Más vendida" \}/);
assert.match(sources.editorialContent, /"reja-fija-idaho": \{ description: "Líneas horizontales · Acabado robusto", bestSellerLabel: "Top ventas" \}/);
assert.match(sources.editorialContent, /"reja-fija-essex": \{ description: "Líneas verticales · Estilo clásico", bestSellerLabel: "Top ventas" \}/);
assert.doesNotMatch(sources.editorialContent, /"reja-fija-lancaster"/);
assert.match(sources.editorialContent, /"reja-abatible-idaho": \{ description: "Tubos cuadrados · Verticales alternas" \}/);
assert.equal((sources.explicitCategory.match(/data\.products\.map/g) || []).length, 1);
assert.doesNotMatch(sources.explicitCategory, /featuredProducts|Productos destacados/);

assert.match(
  sources.styles,
  /\.mw-product-grid\s*{[^}]*grid-template-columns:\s*repeat\(auto-fill, minmax\(min\(100%, 280px\), 1fr\)\)/s
);
assert.match(sources.styles, /\.mw-product-card__media\s*{[^}]*aspect-ratio:\s*9 \/ 10/s);
assert.match(sources.styles, /\.mw-product-card__media img\s*{[^}]*object-fit:\s*cover;[^}]*object-position:\s*center/s);
assert.match(sources.styles, /\.mw-product-card \.mw-product-card__title\s*{[^}]*margin:\s*0;[^}]*-webkit-line-clamp:\s*2/s);
assert.match(sources.styles, /\.mw-product-card__description\s*{[^}]*-webkit-line-clamp:\s*1/s);
assert.match(sources.styles, /\.mw-product-card__description--microcopy\s*{[^}]*-webkit-line-clamp:\s*2/s);
assert.match(sources.styles, /\.mw-product-card__price-rates\s*{[^}]*height:\s*1\.35em;[^}]*flex-wrap:\s*nowrap;[^}]*white-space:\s*nowrap;/s);
assert.match(sources.styles, /\.mw-product-card__badge--discount\s*{[^}]*background:\s*var\(--mw-accent-dark\);[^}]*color:\s*#fff;/s);
assert.match(sources.styles, /\.mw-product-card__badge\.mw-product-card__badge--discount\s*{[^}]*height:\s*36px;[^}]*border:\s*0;[^}]*border-radius:\s*0;[^}]*clip-path:\s*polygon\(0 0, 100% 0, calc\(100% - 14px\) 100%, 0 100%\);[^}]*font-family:\s*"Segoe UI", "Trebuchet MS", sans-serif;[^}]*font-size:\s*20px;[^}]*transform:\s*translate\(-0\.75rem, -0\.75rem\);/s);
assert.match(sources.styles, /\.mw-product-card__price-current--discount\s*{[^}]*color:\s*var\(--mw-accent-dark\);/s);
assert.match(
  sources.styles,
  /@media \(max-width: 640px\)[\s\S]*?\.mw-product-card__description\s*{[^}]*-webkit-line-clamp:\s*2/s
);
assert.match(
  sources.styles,
  /@media \(max-width: 640px\)[\s\S]*?\.mw-product-card \.mw-product-card__title,\s*\.mw-product-card__description\s*{[^}]*min-height:\s*0/s
);
assert.doesNotMatch(sources.styles, /\.mw-product-card__description\s*{\s*min-height:\s*3\.2em/);
assert.match(sources.styles, /\.mw-product-card__cta\s*{[^}]*white-space:\s*nowrap/s);
assert.match(sources.styles, /\.mw-product-card__badges\s*{[^}]*position:\s*absolute[^}]*flex-wrap:\s*wrap/s);
assert.match(
  sources.styles,
  /\.mw-product-card__badge--best-seller\s*{[^}]*background:\s*rgba\(31, 41, 55, 0\.92\)[^}]*color:\s*#fff/s
);
assert.match(sources.styles, /\.mw-product-card__variants\s*{[^}]*flex-wrap:\s*wrap/s);
assert.match(
  sources.styles,
  /\.mw-product-card__variant\s*{[^}]*display:\s*inline-flex;[^}]*align-items:\s*center;[^}]*gap:\s*0\.26rem;/s
);
assert.match(
  sources.styles,
  /\.mw-product-card__variant-icon\s*{[^}]*width:\s*0\.78rem;[^}]*height:\s*0\.78rem;/s
);
assert.match(sources.styles, /\.mw-product-card__link:focus-visible::after/);
assert.match(sources.styles, /\.mw-product-card__variant--link:focus-visible/);
assert.match(sources.styles, /@media \(prefers-reduced-motion: reduce\)[\s\S]*?\.mw-product-card/);

console.log("ProductCard catalog assertions passed");
