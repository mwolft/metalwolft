// Isolated, read-only catalog fixture for validating the Next.js production build.
const http = require("node:http");

const slugs = [
  "reja-fija-albany", "reja-fija-cortland", "reja-fija-maryland", "reja-fija-essex", "reja-fija-idaho",
  "reja-abatible-albany", "reja-abatible-cortland", "reja-abatible-essex", "reja-abatible-idaho", "reja-abatible-maryland-para-ventanas",
  "reja-puerta-albany", "reja-puerta-cortland", "reja-puerta-maryland", "reja-tarifa-demo-1"
];
const category = { id: 1, nombre: "Rejas para ventanas", descripcion: "Catálogo sintético de prueba", parent_id: null, image_url: null, slug: "rejas-para-ventanas", product_count: slugs.length, subcategories: [] };
const products = slugs.map((slug, index) => ({
  id: index + 1, slug, nombre: slug.replaceAll("-", " "), descripcion: "Producto sintético de prueba", descripcion_seo: null,
  titulo_seo: null, h1_seo: null, precio: 150, precio_rebajado: null, porcentaje_rebaja: null,
  categoria_id: 1, category_slug: category.slug, categoria_nombre: category.nombre,
  subcategoria_id: null, subcategoria_nombre: null, imagen: null,
  opening_type: slug.startsWith("reja-abatible") ? "hinged" : "fixed",
  has_abatible: slug.startsWith("reja-abatible"), has_door_model: slug.startsWith("reja-puerta"),
  es_mas_vendido: false, es_nuevo_diseno: false, available_for_sale: true, images: []
}));

http.createServer((request, response) => {
  const path = new URL(request.url, "http://127.0.0.1").pathname;
  let payload;
  if (path === "/api/categories") payload = [category];
  else if (path === "/api/category/rejas-para-ventanas/products") payload = products;
  else if (path === "/api/sitemap/products") payload = products.map(({ slug }) => ({ category_slug: category.slug, slug }));
  else if (path === "/api/delivery-estimate") payload = { start_date: "2026-12-20", end_date: "2026-12-24", automatic_delivery_at: "2026-12-24", is_active: true };
  else if (path.startsWith("/api/rejas-para-ventanas/")) payload = products.find((item) => item.slug === path.split("/").at(-1));
  response.writeHead(payload ? 200 : 404, { "Content-Type": "application/json", "Cache-Control": "no-store" });
  response.end(JSON.stringify(payload || { error: "Not found in synthetic fixture" }));
}).listen(3981, "127.0.0.1", () => process.stdout.write("Synthetic consent build API ready on 127.0.0.1:3981\n"));
