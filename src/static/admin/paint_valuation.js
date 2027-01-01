const calculator = document.querySelector('[data-paint-calculator]');
if (calculator) {
  const containerFields = calculator.querySelector('[data-valuation-container]');
  const directFields = calculator.querySelector('[data-valuation-direct]');
  const customCapacity = calculator.querySelector('[data-custom-capacity]');
  const unitOutput = calculator.querySelector('[data-unit-cost]');
  const totalOutput = calculator.querySelector('[data-total-cost]');
  const amount = (name, digits) => {
    const raw = calculator.elements.namedItem(name)?.value.trim() || '';
    if (!new RegExp(`^\\d+(?:\\.\\d{1,${digits}})?$`).test(raw)) return null;
    const [whole, fraction = ''] = raw.split('.');
    return BigInt(whole) * 10n ** BigInt(digits) + BigInt(fraction.padEnd(digits, '0') || '0');
  };
  const euro = (cents) => (Number(cents) / 100).toLocaleString('es-ES', {
    minimumFractionDigits: 2, maximumFractionDigits: 2,
  }) + ' €';

  function updateCalculator() {
    const byContainer = calculator.elements.namedItem('valuation_input').value === 'container';
    const custom = calculator.elements.namedItem('capacity_choice').value === 'other';
    containerFields.hidden = !byContainer;
    directFields.hidden = byContainer;
    customCapacity.hidden = !byContainer || !custom;
    calculator.elements.namedItem('container_price').required = byContainer;
    calculator.elements.namedItem('custom_capacity_liters').required = byContainer && custom;
    calculator.elements.namedItem('total_cost').required = !byContainer;

    const liters = amount('quantity_liters', 3);
    const capacity = custom
      ? amount('custom_capacity_liters', 3)
      : amount('capacity_choice', 3);
    const price = amount('container_price', 2);
    const direct = amount('total_cost', 2);
    const valid = liters !== null && liters > 0n && (
      byContainer ? capacity !== null && capacity > 0n && price !== null : direct !== null
    );
    if (!valid) {
      unitOutput.textContent = 'Introduce un precio válido';
      totalOutput.textContent = 'Introduce un precio válido';
      return;
    }
    const total = byContainer ? (price * liters + capacity / 2n) / capacity : direct;
    const unit = byContainer
      ? (price * 100000n + capacity / 2n) / capacity
      : (direct * 100000n + liters / 2n) / liters;
    unitOutput.textContent = (Number(unit) / 10000).toLocaleString('es-ES', {
      minimumFractionDigits: 2, maximumFractionDigits: 4,
    }) + ' €/L';
    totalOutput.textContent = euro(total);
  }

  calculator.addEventListener('input', updateCalculator);
  calculator.addEventListener('change', updateCalculator);
  updateCalculator();
}

document.querySelectorAll('.mw-paint-valuation form').forEach((form) => {
  form.addEventListener('submit', (event) => {
    if (form.dataset.submitting === 'true') {
      event.preventDefault();
      return;
    }
    form.dataset.submitting = 'true';
    form.querySelector('button[type="submit"]').disabled = true;
  });
});
