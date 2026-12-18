(() => {
  function parseDecimal(value) {
    const match = value.trim().replace(',', '.').match(/^(\d+)(?:\.(\d+))?$/);
    if (!match) return null;
    const fraction = match[2] || '';
    return {
      units: BigInt(match[1] + fraction),
      scale: 10n ** BigInt(fraction.length)
    };
  }

  function initialize() {
    const regular = document.getElementById('precio');
    const sale = document.getElementById('precio_rebajado');
    const percentage = document.getElementById('porcentaje_rebaja');
    if (!regular || !sale || !percentage) return;

    function update() {
      const regularValue = parseDecimal(regular.value);
      const saleValue = parseDecimal(sale.value);
      if (!regularValue || !saleValue) {
        percentage.value = '';
        return;
      }
      const regularUnits = regularValue.units * saleValue.scale;
      const saleUnits = saleValue.units * regularValue.scale;
      percentage.value = regularUnits > 0n && saleUnits > 0n && saleUnits < regularUnits
        ? String(((regularUnits - saleUnits) * 100n) / regularUnits)
        : '';
    }

    regular.addEventListener('input', update);
    sale.addEventListener('input', update);
    update();
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', initialize, { once: true });
  } else {
    initialize();
  }
})();
