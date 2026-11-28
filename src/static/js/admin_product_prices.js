(() => {
  const root = document.getElementById('product-prices');
  const save = document.getElementById('product-prices-save');
  if (!root || !save) return;

  const cancel = document.getElementById('product-prices-cancel');
  const count = document.getElementById('product-prices-count');
  const message = document.getElementById('product-prices-message');
  const rows = [...root.querySelectorAll('tr[data-product-id]')];
  let busy = false;

  function changedRows() {
    return rows.filter((row) => {
      const input = row.querySelector('input');
      const changed = !input.value || Number(input.value) !== Number(input.defaultValue);
      row.classList.toggle('is-dirty', changed);
      return changed;
    });
  }

  function render() {
    const pending = changedRows().length;
    count.textContent = `${pending} ${pending === 1 ? 'tarifa pendiente' : 'tarifas pendientes'}`;
    save.disabled = busy || pending === 0;
    cancel.disabled = busy || pending === 0;
  }

  rows.forEach((row) => row.querySelector('input').addEventListener('input', () => {
    message.textContent = '';
    render();
  }));
  cancel.addEventListener('click', () => {
    for (const row of rows) row.querySelector('input').value = row.querySelector('input').defaultValue;
    message.textContent = 'Cambios descartados.';
    render();
  });
  save.addEventListener('click', async () => {
    const pending = changedRows();
    if (!pending.length || busy) return;
    const changes = [];
    for (const row of pending) {
      const input = row.querySelector('input');
      if (!input.validity.valid || !input.value) {
        input.focus();
        message.textContent = 'Revisa los precios marcados antes de guardar.';
        return;
      }
      changes.push({ id: Number(row.dataset.productId), original: row.dataset.original,
        price: input.value });
    }
    busy = true;
    render();
    message.textContent = 'Guardando tarifas…';
    try {
      const response = await fetch(window.location.pathname, {
        method: 'POST', credentials: 'same-origin', cache: 'no-store',
        headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': root.dataset.csrf },
        body: JSON.stringify({ changes })
      });
      const result = await response.json();
      if (!response.ok) throw new Error(result.error || 'No se pudieron guardar las tarifas.');
      for (const row of pending) {
        const input = row.querySelector('input');
        row.dataset.original = input.value;
        input.defaultValue = input.value;
      }
      message.textContent = result.cache_revalidated
        ? `${result.saved} tarifas guardadas. La web se actualizará al volver a consultar las páginas.`
        : `${result.saved} tarifas guardadas, pero la actualización de la web está pendiente.`;
    } catch (error) {
      message.textContent = error.message;
    } finally {
      busy = false;
      render();
    }
  });
  render();
})();
