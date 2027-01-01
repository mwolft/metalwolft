(() => {
  const host = document.getElementById('paint-price-chart');
  if (!host) return;
  const points = Array.from(host.querySelectorAll('[data-price]')).map((item) => ({
    value: Number(item.dataset.price), date: item.dataset.date,
  })).filter((item) => Number.isFinite(item.value));
  if (!points.length) return;
  const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
  svg.setAttribute('viewBox', '0 0 640 150');
  svg.setAttribute('preserveAspectRatio', 'none');
  svg.setAttribute('aria-hidden', 'true');
  const low = Math.min(...points.map((item) => item.value));
  const high = Math.max(...points.map((item) => item.value));
  const range = high - low || 1;
  const coordinates = points.map((point, index) => {
    const x = 20 + index * 600 / Math.max(points.length - 1, 1);
    const y = 130 - (point.value - low) * 105 / range;
    return `${x},${y}`;
  });
  const line = document.createElementNS('http://www.w3.org/2000/svg', 'polyline');
  line.setAttribute('points', coordinates.join(' '));
  line.setAttribute('fill', 'none');
  line.setAttribute('stroke', '#193c59');
  line.setAttribute('stroke-width', '3');
  svg.appendChild(line);
  host.appendChild(svg);
  const details = document.createElement('p');
  details.className = 'text-muted';
  details.textContent = `${points[0].date}: ${points[0].value.toFixed(4)} €/L · ${points.at(-1).date}: ${points.at(-1).value.toFixed(4)} €/L`;
  host.after(details);
})();
