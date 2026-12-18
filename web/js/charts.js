function esc(v) {
  return String(v ?? '').replaceAll('&', '&amp;').replaceAll('<', '&lt;').replaceAll('>', '&gt;').replaceAll('"', '&quot;');
}
function niceNum(v) {
  if (v === null || v === undefined || Number.isNaN(Number(v))) return '';
  const n = Number(v);
  if (Math.abs(n) >= 10000) return `${Math.round(n / 1000).toLocaleString('ko-KR')}k`;
  if (Math.abs(n) >= 1000) return Math.round(n).toLocaleString('ko-KR');
  if (Math.abs(n) >= 10) return String(Math.round(n));
  return String(Math.round(n * 10) / 10);
}
function tickNum(v, range) {
  const n = Number(v);
  if (!Number.isFinite(n)) return '';
  if (range < 0.02) return n.toFixed(4);
  if (range < 0.2) return n.toFixed(2);
  if (range < 2) return n.toFixed(1);
  return niceNum(n);
}
function yBounds(series, opts = {}) {
  const vals = [];
  for (const s of series) for (const p of s.points || []) if (p.y !== null && p.y !== undefined && Number.isFinite(Number(p.y))) vals.push(Number(p.y));
  for (const t of opts.thresholds || []) if (t.value !== null && t.value !== undefined && Number.isFinite(Number(t.value))) vals.push(Number(t.value));
  if (!vals.length) return [0, 1];
  const hasMin = opts.yMin !== undefined, hasMax = opts.yMax !== undefined;
  let min = hasMin ? opts.yMin : Math.min(...vals);
  let max = hasMax ? opts.yMax : Math.max(...vals);
  if (opts.includeZero) { min = Math.min(0, min); max = Math.max(0, max); }
  if (min === max) { min -= 1; max += 1; }
  if (hasMin && hasMax) return [min, max];
  const pad = (max - min) * 0.12;
  return [hasMin || (opts.includeZero && min === 0) ? min : min - pad, hasMax ? max : max + pad];
}

export function lineChart(series, opts = {}) {
  const W = opts.width || 680, H = opts.height || 240;
  const L = 50, R = 18, T = 16, B = 42;
  const plotW = W - L - R, plotH = H - T - B;
  const labels = opts.labels || (series[0]?.points || []).map((p) => p.x);
  const n = labels.length;
  if (!n) return `<div class="empty-state small">표시할 데이터가 없습니다.</div>`;
  const [yMin, yMax] = yBounds(series, opts);
  const x = (i) => L + (n <= 1 ? plotW / 2 : (i / (n - 1)) * plotW);
  const y = (v) => T + (1 - (Number(v) - yMin) / (yMax - yMin)) * plotH;
  const ticks = 4;
  let svg = `<svg class="chart-svg" viewBox="0 0 ${W} ${H}" role="img" aria-label="${esc(opts.title || '그래프')}">`;
  for (let t = 0; t <= ticks; t++) {
    const val = yMin + ((yMax - yMin) * t) / ticks;
    const yy = y(val);
    svg += `<line x1="${L}" y1="${yy.toFixed(1)}" x2="${W - R}" y2="${yy.toFixed(1)}" stroke="#e8e2d6" stroke-width="1"/>`;
    svg += `<text x="${L - 7}" y="${(yy + 4).toFixed(1)}" text-anchor="end" font-size="10" fill="#7b8983">${esc(tickNum(val, yMax - yMin))}</text>`;
  }
  for (const th of opts.thresholds || []) {
    if (th.value === null || th.value === undefined || !Number.isFinite(Number(th.value))) continue;
    const yy = y(th.value);
    if (yy < T || yy > H - B) continue;
    svg += `<line x1="${L}" y1="${yy.toFixed(1)}" x2="${W - R}" y2="${yy.toFixed(1)}" stroke="${th.color || '#b56e2c'}" stroke-width="1" stroke-dasharray="5 4"/>`;
    if (th.label) svg += `<text x="${W - R}" y="${(yy - 4).toFixed(1)}" text-anchor="end" font-size="10" fill="${th.color || '#b56e2c'}">${esc(th.label)}</text>`;
  }
  const tickEvery = Math.max(1, Math.ceil(n / (opts.maxXLabels || 7)));
  for (let i = 0; i < n; i += tickEvery) {
    svg += `<text x="${x(i).toFixed(1)}" y="${H - 16}" text-anchor="middle" font-size="10" fill="#7b8983">${esc(labels[i])}</text>`;
  }
  if ((n - 1) % tickEvery !== 0) {
    svg += `<text x="${x(n - 1).toFixed(1)}" y="${H - 16}" text-anchor="end" font-size="10" fill="#7b8983">${esc(labels[n - 1])}</text>`;
  }
  series.forEach((s, si) => {
    const color = s.color || '#1d5b47';
    let path = '', started = false, circle = '';
    (s.points || []).forEach((p, i) => {
      if (p.y === null || p.y === undefined || !Number.isFinite(Number(p.y))) { started = false; return; }
      const px = x(i), py = y(p.y);
      path += `${started ? ' L' : ' M'}${px.toFixed(1)} ${py.toFixed(1)}`;
      started = true;
      if (n <= 40) circle += `<circle cx="${px.toFixed(1)}" cy="${py.toFixed(1)}" r="2.4" fill="${color}"><title>${esc(p.x)}: ${esc(p.y)}</title></circle>`;
    });
    if (path) svg += `<path d="${path.trim()}" fill="none" stroke="${color}" stroke-width="${s.width || 2}" stroke-linejoin="round" stroke-linecap="round" stroke-dasharray="${s.dashed ? '6 4' : 'none'}"/>`;
    svg += circle;
  });
  svg += '</svg>';
  let legend = '';
  if (series.length > 1 || opts.showLegend) {
    legend = `<div class="chart-legend">${series.map((s) => `<span><i class="legend-dot" style="background:${s.color || '#1d5b47'}"></i>${esc(s.name)}</span>`).join('')}</div>`;
  }
  return `<div class="chart-box">${svg}${legend}</div>`;
}

export function barChart(items, opts = {}) {
  const W = opts.width || 680, H = opts.height || 220;
  const L = 46, R = 14, T = 16, B = 50;
  const plotW = W - L - R, plotH = H - T - B;
  const max = Math.max(1, ...items.map((x) => Number(x.value) || 0));
  const n = items.length;
  if (!n) return `<div class="empty-state small">표시할 데이터가 없습니다.</div>`;
  const slot = plotW / n;
  const bw = Math.min(34, Math.max(8, slot * 0.56));
  let svg = `<svg class="chart-svg" viewBox="0 0 ${W} ${H}" role="img" aria-label="${esc(opts.title || '막대그래프')}">`;
  for (let t = 0; t <= 4; t++) {
    const val = (max * t) / 4;
    const yy = T + plotH * (1 - t / 4);
    svg += `<line x1="${L}" y1="${yy.toFixed(1)}" x2="${W - R}" y2="${yy.toFixed(1)}" stroke="#e8e2d6" stroke-width="1"/>`;
    svg += `<text x="${L - 6}" y="${(yy + 3).toFixed(1)}" text-anchor="end" font-size="10" fill="#7b8983">${esc(niceNum(val))}</text>`;
  }
  const every = Math.max(1, Math.ceil(n / (opts.maxLabels || 24)));
  items.forEach((it, i) => {
    const v = Number(it.value) || 0;
    const bh = (v / max) * plotH;
    const xx = L + slot * i + (slot - bw) / 2;
    const yy = T + plotH - bh;
    const color = it.color || opts.color || '#1d5b47';
    svg += `<rect x="${xx.toFixed(1)}" y="${yy.toFixed(1)}" width="${bw.toFixed(1)}" height="${Math.max(0, bh).toFixed(1)}" rx="4" fill="${color}"><title>${esc(it.label)}: ${esc(niceNum(it.value))}</title></rect>`;
    if (i % every === 0) {
      svg += `<text x="${(xx + bw / 2).toFixed(1)}" y="${H - 18}" text-anchor="middle" font-size="9" fill="#7b8983">${esc(it.label)}</text>`;
    }
    if (it.showValue) svg += `<text x="${(xx + bw / 2).toFixed(1)}" y="${(yy - 4).toFixed(1)}" text-anchor="middle" font-size="9" fill="#4d5e57">${esc(niceNum(it.value))}</text>`;
  });
  svg += '</svg>';
  return `<div class="chart-box">${svg}</div>`;
}

export function dualLineChart(series, opts = {}) { return lineChart(series, opts); }

export function pressureFootSvg(left, right, opts = {}) {
  // 실제 부착된 뒤꿈치·발볼 두 지점만 표현한다. 발바닥 전체 압력 분포는 그리지 않는다.
  const available = opts.pressureAvailable !== false;
  const foot = (side, values) => {
    const heel = values?.heel ?? null;
    const ball = values?.ball ?? null;
    const heelR = available && heel !== null ? 5 + 8 * Math.max(0, Math.min(1, Number(heel))) : 4;
    const ballR = available && ball !== null ? 5 + 8 * Math.max(0, Math.min(1, Number(ball))) : 4;
    const color = (v) => (v === null ? '#c7c2b5' : `rgba(29,91,71,${0.22 + 0.72 * Math.max(0, Math.min(1, Number(v)))})`);
    const flip = side === 'left' ? 1 : -1;
    return `<div class="foot-svg-wrap"><h4>${side === 'left' ? '왼발' : '오른발'}</h4>
      <svg viewBox="0 0 160 220" aria-label="${side === 'left' ? '왼발' : '오른발'} 뒤꿈치 발볼 압력">
        <g transform="translate(${80 + flip * 0} 0) scale(${flip} 1) translate(${flip === 1 ? 0 : -160} 0)">
          <path d="M72 18c18-9 37 6 38 33 1 22-8 42-9 63-1 16 3 32 2 50-1 16-13 28-28 28-18 0-31-16-31-38 0-22 8-38 8-60 0-20-5-37-5-52 0-13 9-20 25-24Z" fill="#fffdf9" stroke="#b9c7bf" stroke-width="2"/>
          <ellipse cx="79" cy="169" rx="${Math.min(21, heelR + 10)}" ry="18" fill="${color(heel)}" stroke="#1d5b47" stroke-width="1.2" opacity="0.95"/>
          <ellipse cx="79" cy="63" rx="${Math.min(23, ballR + 11)}" ry="18" fill="${color(ball)}" stroke="#1d5b47" stroke-width="1.2" opacity="0.95"/>
          <text x="79" y="173" text-anchor="middle" font-size="9" fill="#173d31">뒤꿈치</text>
          <text x="79" y="67" text-anchor="middle" font-size="9" fill="#173d31">발볼</text>
        </g>
      </svg>
      <div class="foot-note">${available ? `뒤꿈치 ${heel === null ? '미측정' : Number(heel).toFixed(2)} · 발볼 ${ball === null ? '미측정' : Number(ball).toFixed(2)}` : '압력센서 없음 · 미측정'}</div>
    </div>`;
  };
  return `<div class="foot-diagram">${foot('left', left)}${foot('right', right)}</div><p class="tiny muted mt-8">표시된 두 지점(뒤꿈치·발볼)만 실제 센서 값입니다. 발바닥 전체 압력 분포는 측정하지 않아 표시하지 않습니다.</p>`;
}

export function probBar(p) {
  const v = p === null || p === undefined ? 0 : Math.max(0, Math.min(1, Number(p)));
  return `<div class="prob-bar"><i style="width:${(v * 100).toFixed(0)}%"></i></div>`;
}
