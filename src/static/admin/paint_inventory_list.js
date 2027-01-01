document.addEventListener("DOMContentLoaded", function () {
  const list = document.getElementById("paint-inventory-list");
  if (!list) return;

  const cards = Array.from(list.querySelectorAll(".mw-paint-inventory__card"));
  const filters = Array.from(document.querySelectorAll(".mw-paint-inventory__filters [data-filter]"));
  const search = document.getElementById("paint-inventory-search");
  const sort = document.getElementById("paint-inventory-sort");
  const count = document.getElementById("paint-inventory-results");
  const empty = document.getElementById("paint-inventory-empty");
  const storageKey = "mw_paint_inventory_favorites_v1";
  const knownIds = new Set(cards.map((card) => card.dataset.id));
  const collator = new Intl.Collator("es", { sensitivity: "base" });
  const normalize = (value) => value.normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase();
  let favorites = new Set();
  let activeFilter = "all";

  try {
    const saved = JSON.parse(localStorage.getItem(storageKey) || "[]");
    if (Array.isArray(saved)) {
      favorites = new Set(saved.map(String).filter((id) => knownIds.has(id)));
    }
  } catch (_) {
    // The list remains usable when browser storage is disabled.
  }

  function render() {
    const query = normalize(search.value.trim());
    const ordered = cards.map((card, index) => ({ card, index }));
    ordered.sort((left, right) => {
      const a = left.card;
      const b = right.card;
      if (sort.value === "favorites") {
        const rank = Number(favorites.has(b.dataset.id)) - Number(favorites.has(a.dataset.id));
        if (rank) return rank;
      } else if (sort.value === "stock") {
        const rank = Number(a.dataset.stock) - Number(b.dataset.stock);
        if (rank) return rank;
      } else {
        const rank = collator.compare(a.dataset.name, b.dataset.name);
        if (rank) return rank;
      }
      return left.index - right.index;
    });

    let visible = 0;
    ordered.forEach(({ card }) => {
      const favorite = favorites.has(card.dataset.id);
      const button = card.querySelector(".mw-paint-inventory__favorite");
      button.setAttribute("aria-pressed", String(favorite));
      button.setAttribute("aria-label", `${favorite ? "Quitar" : "Marcar"} ${card.dataset.name} ${favorite ? "de favoritas" : "como favorita"}`);
      button.title = favorite ? "Quitar de favoritas" : "Marcar como favorita";
      button.querySelector(".glyphicon").className = `glyphicon glyphicon-star${favorite ? "" : "-empty"}`;

      const matchesFilter = activeFilter === "all" ||
        (activeFilter === "favorites" && favorite) ||
        (activeFilter === "primer" && card.dataset.category === "imprimacion") ||
        (activeFilter === "enamel" && card.dataset.category === "esmalte") ||
        (activeFilter === "spray" && card.dataset.spray === "true");
      card.hidden = !matchesFilter || !normalize(card.dataset.search).includes(query);
      if (!card.hidden) visible++;
      list.appendChild(card);
    });
    count.textContent = `${visible} ${visible === 1 ? "pintura" : "pinturas"}`;
    if (empty) empty.hidden = visible !== 0;
  }

  cards.forEach((card) => {
    card.querySelector(".mw-paint-inventory__favorite").addEventListener("click", () => {
      const id = card.dataset.id;
      if (favorites.has(id)) favorites.delete(id);
      else favorites.add(id);
      try {
        localStorage.setItem(storageKey, JSON.stringify(Array.from(favorites)));
      } catch (_) {
        // Keep the in-memory preference for this page when storage is disabled.
      }
      render();
    });
  });
  filters.forEach((button) => {
    button.addEventListener("click", () => {
      activeFilter = button.dataset.filter;
      filters.forEach((item) => item.setAttribute("aria-pressed", String(item === button)));
      render();
    });
  });
  search.addEventListener("input", render);
  sort.addEventListener("change", render);
  render();
});
