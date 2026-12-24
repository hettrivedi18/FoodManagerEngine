// Pies sold and forecast. Drawn at its real size, so the labels are never scaled down.
const PHONE_SOLD_DAYS = 4;
const days = JSON.parse(document.getElementById('chart-data').textContent);
const chart = document.getElementById('chart');
const phone = matchMedia('(max-width:760px)');

function add(parent, name, attributes, text) {
  const node = document.createElementNS('http://www.w3.org/2000/svg', name);
  for (const key in attributes) node.setAttribute(key, attributes[key]);
  if (text !== undefined) node.textContent = text;
  parent.appendChild(node);
  return node;
}

function draw() {
  const sold = days.filter(day => !day.forecast), forecast = days.filter(day => day.forecast);
  const shown = (phone.matches ? sold.slice(-PHONE_SOLD_DAYS) : sold).concat(forecast);
  const width = chart.clientWidth, left = 36, top = 20, bottom = 200;
  const max = Math.max(250, ...shown.map(day => day.pies));
  const step = (width - left) / shown.length, bar = Math.min(40, step * 0.72);
  const height = pies => pies / max * (bottom - top);

  chart.replaceChildren();
  chart.setAttribute('viewBox', `0 0 ${width} 240`);
  const hatch = add(add(chart, 'defs', {}), 'pattern',
    { id: 'hatch', width: 6, height: 6, patternUnits: 'userSpaceOnUse', patternTransform: 'rotate(45)' });
  add(hatch, 'rect', { width: 6, height: 6, fill: '#8FB4E0' });
  add(hatch, 'rect', { width: 3, height: 6, fill: '#2E6DB4' });

  for (let pies = 0; pies <= max; pies += 100) {
    const y = bottom - height(pies);
    add(chart, 'line', { x1: left, x2: width, y1: y, y2: y, stroke: '#E3E8E5' });
    add(chart, 'text', { x: left - 8, y: y + 4, 'text-anchor': 'end' }, pies);
  }
  shown.forEach((day, i) => {
    const middle = left + (i + 0.5) * step, y = bottom - height(day.pies);
    add(chart, 'rect', { x: middle - bar / 2, y, width: bar, height: height(day.pies), rx: 6,
      fill: day.forecast ? 'url(#hatch)' : '#2F7D4F' });
    add(chart, 'text', { x: middle, y: y - 6, 'text-anchor': 'middle' }, day.pies);
    add(chart, 'text', { x: middle, y: bottom + 18, 'text-anchor': 'middle' }, day.day);
    if (day.tag) add(chart, 'text', { x: middle, y: bottom + 34, 'text-anchor': 'middle', class: 'tag' }, day.tag);
  });
}

new ResizeObserver(draw).observe(chart);
