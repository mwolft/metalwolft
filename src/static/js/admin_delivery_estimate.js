(() => {
  const root = document.getElementById('admin-delivery-widget');
  if (!root) return;

  const baseOutput = document.getElementById('admin-delivery-base');
  const rangeOutput = document.getElementById('admin-delivery-range');
  const summary = document.getElementById('admin-delivery-summary');
  const message = document.getElementById('admin-delivery-message');
  const monthsRoot = document.getElementById('admin-delivery-months');
  const save = document.getElementById('admin-delivery-save');
  const reset = document.getElementById('admin-delivery-reset');
  const previous = document.getElementById('admin-delivery-prev');
  const next = document.getElementById('admin-delivery-next');
  const jump = document.getElementById('admin-delivery-jump');
  let savedBase = Number(root.dataset.base);
  let savedRange = Number(root.dataset.range);
  let base = savedBase;
  let range = savedRange;
  let offset = 0;
  let requestNumber = 0;
  let preview = JSON.parse(root.dataset.initial || 'null');
  let firstMonth = preview?.months?.[0]
    ? preview.months[0].year * 12 + preview.months[0].month - 1
    : null;

  const monthLabel = (year, month) => new Intl.DateTimeFormat('es-ES', {
    month: 'long', year: 'numeric', timeZone: 'UTC'
  }).format(new Date(Date.UTC(year, month - 1, 1)));

  const formatInterval = (startIso, endIso) => {
    const [startYear, startMonth, startDay] = startIso.split('-').map(Number);
    const [endYear, endMonth, endDay] = endIso.split('-').map(Number);
    const month = (year, number) => new Intl.DateTimeFormat('es-ES', {
      month: 'long', timeZone: 'UTC'
    }).format(new Date(Date.UTC(year, number - 1, 1)));
    if (startYear === endYear && startMonth === endMonth) {
      return `${startDay} – ${endDay} de ${month(endYear, endMonth)} de ${endYear}`;
    }
    const start = `${startDay} de ${month(startYear, startMonth)}`;
    const end = `${endDay} de ${month(endYear, endMonth)} de ${endYear}`;
    return startYear === endYear ? `${start} – ${end}` : `${start} de ${startYear} – ${end}`;
  };

  function renderMonth(month) {
    const section = document.createElement('div');
    section.className = 'admin-delivery__month';
    const title = document.createElement('h5');
    title.textContent = monthLabel(month.year, month.month);
    section.append(title);
    const grid = document.createElement('div');
    grid.className = 'admin-delivery__days';
    for (const label of ['L', 'M', 'X', 'J', 'V', 'S', 'D']) {
      const weekday = document.createElement('span');
      weekday.className = 'admin-delivery__weekday';
      weekday.textContent = label;
      grid.append(weekday);
    }
    for (const week of month.weeks) {
      for (const day of week) {
        const cell = document.createElement('span');
        if (day) {
          if (day.commitment?.units > 0) {
            const dayNumber = document.createElement('span');
            dayNumber.className = 'admin-delivery__day-number';
            dayNumber.textContent = String(day.day);
            const badge = document.createElement('span');
            badge.className = 'admin-delivery__commitment';
            badge.textContent = String(day.commitment.units);
            const detail = `${day.commitment.units} ${day.commitment.units === 1 ? 'reja' : 'rejas'} · `
              + `${day.commitment.orders} ${day.commitment.orders === 1 ? 'pedido' : 'pedidos'}`;
            badge.title = detail;
            badge.setAttribute('aria-label', detail);
            cell.append(dayNumber, badge);
          } else {
            cell.textContent = String(day.day);
          }
          cell.className = [
            day.commitment?.units > 0 && 'admin-delivery__day--committed',
            day.weekend && 'admin-delivery__day--weekend',
            day.in_range && 'admin-delivery__day--range',
            day.holiday && 'admin-delivery__day--holiday',
            day.today && 'admin-delivery__day--today'
          ].filter(Boolean).join(' ');
          cell.title = `${day.iso}${day.holiday ? ' · festivo nacional' : ''}${day.today ? ' · hoy' : ''}`;
        }
        grid.append(cell);
      }
    }
    section.append(grid);
    return section;
  }

  function render() {
    baseOutput.value = String(base);
    baseOutput.textContent = String(base);
    rangeOutput.value = String(range);
    rangeOutput.textContent = String(range);
    const dirty = base !== savedBase || range !== savedRange;
    save.disabled = !dirty || !preview;
    reset.disabled = !dirty;
    previous.disabled = offset <= -12;
    next.disabled = offset >= 36;
    monthsRoot.replaceChildren(...(preview?.months || []).map(renderMonth));
    if (preview) {
      summary.textContent = formatInterval(preview.estimate.start_date, preview.estimate.end_date);
      const startMonth = Number(preview.estimate.start_date.slice(0, 4)) * 12
        + Number(preview.estimate.start_date.slice(5, 7)) - 1;
      const endMonth = Number(preview.estimate.end_date.slice(0, 4)) * 12
        + Number(preview.estimate.end_date.slice(5, 7)) - 1;
      const visibleStart = preview.months[0].year * 12 + preview.months[0].month - 1;
      jump.hidden = startMonth <= visibleStart + 1 && endMonth >= visibleStart;
    } else {
      summary.textContent = 'Previsión no disponible';
      jump.hidden = true;
    }
  }

  async function refresh() {
    const currentRequest = ++requestNumber;
    save.disabled = true;
    message.textContent = 'Calculando previsión…';
    const params = new URLSearchParams({ delivery_days: String(base), range_days: String(range),
      month_offset: String(offset) });
    try {
      const response = await fetch(`${root.dataset.previewUrl}?${params}`, { cache: 'no-store' });
      const result = await response.json();
      if (currentRequest !== requestNumber) return;
      if (!response.ok) throw new Error(result.error || 'No se pudo calcular la previsión.');
      preview = result;
      if (firstMonth === null) firstMonth = result.months[0].year * 12 + result.months[0].month - 1;
      message.textContent = '';
      render();
    } catch (error) {
      if (currentRequest !== requestNumber) return;
      preview = null;
      message.textContent = error.message;
      render();
    }
  }

  root.querySelectorAll('[data-adjust]').forEach((button) => {
    button.addEventListener('click', () => {
      const [field, step] = button.dataset.adjust.split(':');
      if (field === 'base') base = Math.max(0, Math.min(365, base + Number(step)));
      else range = Math.max(0, Math.min(365, range + Number(step)));
      render();
      refresh();
    });
  });
  previous.addEventListener('click', () => { offset = Math.max(-12, offset - 1); refresh(); });
  next.addEventListener('click', () => { offset = Math.min(36, offset + 1); refresh(); });
  jump.addEventListener('click', () => {
    if (firstMonth === null || !preview) return;
    const year = Number(preview.estimate.start_date.slice(0, 4));
    const month = Number(preview.estimate.start_date.slice(5, 7));
    offset = Math.max(-12, Math.min(36, year * 12 + month - 1 - firstMonth));
    refresh();
  });
  reset.addEventListener('click', () => {
    base = savedBase;
    range = savedRange;
    offset = 0;
    refresh();
  });
  save.addEventListener('click', async () => {
    save.disabled = true;
    message.textContent = 'Guardando…';
    const form = new URLSearchParams({ csrf_token: root.dataset.csrf,
      delivery_days: String(base), range_days: String(range),
      original_delivery_days: String(savedBase), original_range_days: String(savedRange) });
    try {
      const response = await fetch(root.dataset.saveUrl, {
        method: 'POST', headers: { 'Content-Type': 'application/x-www-form-urlencoded' },
        body: form, cache: 'no-store'
      });
      const result = await response.json();
      if (!response.ok) throw new Error(result.error || 'No se pudieron guardar los cambios.');
      savedBase = base;
      savedRange = range;
      preview = result.preview;
      message.textContent = result.cache_revalidated
        ? 'Cambios guardados. La previsión pública se actualizará al volver a consultar las páginas.'
        : 'Cambios guardados, pero la actualización de la previsión pública está pendiente.';
      render();
    } catch (error) {
      message.textContent = error.message;
      render();
    }
  });
  render();
  if (!preview) refresh();
})();
