import assert from "node:assert/strict";
import { serializeJsonLd } from "../components/seo/serializeJsonLd.ts";

const cases = [
  { name: "Reja Albany", description: "Alto 95 cm × Ancho 80 cm" },
  { name: 'Reja "Niño"', description: "Acero & pintura <mate> — edición" },
  { name: "</script><script>window.__synthetic_xss_marker=1</script>" },
  [{ name: "Categoría: rejas <abatibles>" }, { name: "Reja fija" }]
];

for (const data of cases) {
  const serialized = serializeJsonLd(data);
  assert.deepEqual(JSON.parse(serialized), data);
  assert.doesNotMatch(serialized, /</);
  assert.doesNotMatch(serialized, /<\/script/i);
}

const injectedHtml = `<script type="application/ld+json">${serializeJsonLd(cases[2])}</script>`;
assert.equal((injectedHtml.match(/<script\b/g) || []).length, 1);
assert.equal((injectedHtml.match(/<\/script>/g) || []).length, 1);

console.log("JSON-LD HTML serialization checks passed");
