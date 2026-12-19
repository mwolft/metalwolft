(() => {
  const panel = document.getElementById("paint-inventory-form");
  if (!panel) return;
  const form = panel.querySelector("form");
  const preview = document.getElementById("paint-projected-balance");
  const button = document.getElementById("paint-submit");
  const current = Number(panel.dataset.stock);

  const liters = (name) => {
    const value = form.elements.namedItem(name)?.value?.trim() ?? "";
    if (!/^\d+(?:\.\d{1,3})?$/.test(value)) return null;
    const milliliters = Math.round(Number(value) * 1000);
    return Number.isSafeInteger(milliliters) ? milliliters : null;
  };

  function updatePreview() {
    const before = Math.round(current * 1000);
    let after = null;
    if (panel.dataset.kind === "count") {
      after = liters("observed_liters");
    } else if (panel.dataset.kind === "purchase") {
      const count = Number(form.elements.namedItem("bottle_count")?.value);
      const capacity = liters("capacity_liters");
      if (Number.isSafeInteger(count) && count > 0 && capacity !== null && capacity > 0) {
        after = before + count * capacity;
      }
    } else {
      const quantity = liters("quantity_liters");
      if (quantity !== null && quantity > 0) {
        after = before + (panel.dataset.kind === "initial" ? quantity : -quantity);
      }
    }
    preview.textContent = after === null
      ? "Saldo previsto: introduce los datos de la operación."
      : after < 0
        ? "Saldo previsto: negativo; esta operación no se puede registrar."
        : `Saldo previsto: ${(after / 1000).toFixed(3)} L (sujeto a validación al guardar).`;
  }

  form.addEventListener("input", updatePreview);
  form.addEventListener("submit", (event) => {
    if (form.dataset.submitting === "true") {
      event.preventDefault();
      return;
    }
    form.dataset.submitting = "true";
    button.disabled = true;
  });
  updatePreview();
})();
