const el = id => document.getElementById(id);
const day = 86400000;
const utcDay = value => new Date(value).toISOString().slice(0, 10);
const utcTime = value => value ? new Date(value).toISOString().slice(0, 16).replace('T', ' ') : 'Unverified';
const number = new Intl.NumberFormat('en', {maximumSignificantDigits: 8});
const percent = value => Number.isFinite(value) ? (100 * value).toFixed(2) + '%' : 'Unavailable';
function element(tag, text) {
  const node = document.createElement(tag);
  node.textContent = text;
  return node;
}
async function api(path, body) {
  const headers = {};
  if (el('token').value && body !== undefined) headers.Authorization = 'Bearer ' + el('token').value;
  if (body !== undefined) headers['Content-Type'] = 'application/json';
  const response = await fetch(path, {method: body === undefined ? 'GET' : 'POST', headers,
    body: body === undefined ? undefined : JSON.stringify(body), signal: AbortSignal.timeout(15000)});
  if (!response.ok) {
    const error = await response.json().catch(() => ({}));
    const detail = error.detail;
    throw Error(Array.isArray(detail) ? detail.map(item => item.msg).join('. ') : detail || 'HTTP ' + response.status);
  }
  return response.json();
}
function stats(id, entries) {
  const list = el(id);
  list.replaceChildren(...entries.map(([label, value]) => {
    const group = document.createElement('div');
    group.append(element('dt', label), element('dd', value));
    return group;
  }));
  list.hidden = !entries.length;
}
function plot(points, label, format, gapMs = Infinity) {
  const chart = el('chart'), figure = chart.closest('figure');
  chart.replaceChildren();
  figure.hidden = true;
  const valid = points.filter(p => Number.isFinite(p.time) && Number.isFinite(p.value));
  if (valid.length < 2) return;
  const times = valid.map(p => p.time), values = valid.map(p => p.value);
  const first = Math.min(...times), last = Math.max(...times), low = Math.min(...values), high = Math.max(...values);
  if (first === last) return;
  const xy = p => [8 + 984 * (p.time - first) / (last - first), high === low ? 90 : 172 - 164 * (p.value - low) / (high - low)];
  const svg = (name, attrs) => {
    const node = document.createElementNS('http://www.w3.org/2000/svg', name);
    for (const [key, val] of Object.entries(attrs)) node.setAttribute(key, val);
    chart.append(node);
  };
  let segment = [];
  function draw() {
    if (segment.length === 1) svg('circle', {cx: segment[0][0], cy: segment[0][1], r: 2, fill: '#87e1c6'});
    if (segment.length > 1) svg('polyline', {points: segment.map(p => p.join(',')).join(' '), fill: 'none',
      stroke: '#87e1c6', 'stroke-width': 2, 'vector-effect': 'non-scaling-stroke'});
    segment = [];
  }
  valid.forEach((p, i) => {
    if (i && p.time - valid[i-1].time > gapMs) draw();
    segment.push(xy(p));
  });
  draw();
  figure.querySelector('figcaption').textContent = label + ' · ' + utcTime(first) + ' to ' + utcTime(last) +
    ' UTC · Range ' + format(low) + ' – ' + format(high);
  figure.hidden = false;
}
