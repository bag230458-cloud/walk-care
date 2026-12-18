/* 효자신 — SVG 차트 (외부 라이브러리 없음 · 청록 기본, 변화 구간 주황/빨강 강조) */
(function () {
  "use strict";
  const HY = (window.HY = window.HY || {});
  const esc = HY.esc;
  const charts = (HY.charts = {});
  let uid = 0;

  const C = {
    teal: "#0E9F8E",
    tealDark: "#0B7F73",
    tealSoft: "#A7E3DA",
    tealPale: "#E6F7F4",
    orange: "#F08A24",
    orangeSoft: "#FDE7CF",
    red: "#E5484D",
    redSoft: "#FBD5D6",
    blue: "#3B82C4",
    violet: "#7C6BD6",
    grid: "#E8F0F1",
    axis: "#8A9BA3",
    ink: "#5B6B7C",
    missing: "#D7E1E3",
  };

  function niceMax(value) {
    if (!value || value <= 0) return 10;
    const exp = Math.pow(10, Math.floor(Math.log10(value)));
    const f = value / exp;
    let nf;
    if (f <= 1) nf = 1;
    else if (f <= 1.5) nf = 1.5;
    else if (f <= 2) nf = 2;
    else if (f <= 2.5) nf = 2.5;
    else if (f <= 3) nf = 3;
    else if (f <= 4) nf = 4;
    else if (f <= 5) nf = 5;
    else if (f <= 6) nf = 6;
    else if (f <= 8) nf = 8;
    else nf = 10;
    return nf * exp;
  }
  charts.niceMax = niceMax;

  function shortDate(dateStr) {
    if (!dateStr) return "";
    const p = String(dateStr).split("-");
    if (p.length !== 3) return String(dateStr);
    return `${Number(p[1])}/${Number(p[2])}`;
  }
  charts.shortDate = shortDate;

  function isMissing(d) {
    return d.steps === null || d.steps === undefined;
  }

  /* ------------------------------------------------------ 7/28일 추이 라인 */
  charts.trendChart = function (opts) {
    const days = opts.days || [];
    const height = opts.height || 220;
    const compact = !!opts.compact;
    const W = opts.width || 440;
    const H = height;
    const padL = compact ? 8 : 46;
    const padR = compact ? 8 : 12;
    const padT = compact ? 10 : 16;
    const padB = compact ? 8 : 28;
    const plotW = W - padL - padR;
    const plotH = H - padT - padB;
    if (!days.length) return `<div class="chart-empty">표시할 활동 데이터가 없어요.</div>`;
    let maxV = 0;
    days.forEach((d) => {
      if (!isMissing(d)) maxV = Math.max(maxV, Number(d.steps));
      if (d.m !== null && d.m !== undefined) maxV = Math.max(maxV, Number(d.m));
    });
    if (opts.baseline !== undefined && opts.baseline !== null) maxV = Math.max(maxV, Number(opts.baseline));
    const yMax = niceMax(maxV * 1.12 || 10);
    const n = days.length;
    const x = (i) => (n === 1 ? padL + plotW / 2 : padL + (i / (n - 1)) * plotW);
    const y = (v) => padT + plotH - (Number(v) / yMax) * plotH;
    const id = `tc${++uid}`;
    const parts = [];
    parts.push(`<defs>
      <linearGradient id="${id}-area" x1="0" y1="0" x2="0" y2="1">
        <stop offset="0%" stop-color="${C.teal}" stop-opacity="0.22"/>
        <stop offset="100%" stop-color="${C.teal}" stop-opacity="0"/>
      </linearGradient>
      <pattern id="${id}-hatch" width="5" height="5" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">
        <rect width="5" height="5" fill="#F4F8F8"/><line x1="0" y1="0" x2="0" y2="5" stroke="${C.missing}" stroke-width="2"/>
      </pattern>
    </defs>`);
    if (!compact) {
      for (let i = 0; i <= 3; i++) {
        const v = (yMax / 3) * i;
        const gy = y(v);
        parts.push(`<line x1="${padL}" y1="${gy}" x2="${W - padR}" y2="${gy}" stroke="${C.grid}" stroke-width="1"/>`);
        parts.push(`<text x="${padL - 8}" y="${gy + 4}" text-anchor="end" class="chart-tick">${HY.fmtInt(v)}</text>`);
      }
    }
    // signal bands + missing strips
    const slot = n > 1 ? plotW / (n - 1) : plotW;
    days.forEach((d, i) => {
      const cx = x(i);
      if (d.activity_signal) {
        const bw = Math.max(18, Math.min(46, slot * 0.9));
        parts.push(`<rect x="${(cx - bw / 2).toFixed(1)}" y="${padT}" width="${bw.toFixed(1)}" height="${plotH}" rx="8" fill="${C.red}" opacity="0.07"/>`);
      }
      if (isMissing(d)) {
        const bw = Math.max(8, Math.min(20, slot * 0.5));
        parts.push(`<rect data-missing="1" x="${(cx - bw / 2).toFixed(1)}" y="${(padT + plotH - 8).toFixed(1)}" width="${bw.toFixed(1)}" height="8" rx="2" fill="url(#${id}-hatch)" stroke="${C.missing}" stroke-width="1"><title>${esc(d.date)} · 기록 없음</title></rect>`);
      }
    });
    // baseline
    const basePts = [];
    days.forEach((d, i) => {
      const m = d.m !== null && d.m !== undefined ? d.m : opts.baseline;
      if (m !== null && m !== undefined) basePts.push(`${x(i).toFixed(1)},${y(m).toFixed(1)}`);
    });
    if (basePts.length > 1) {
      parts.push(`<polyline points="${basePts.join(" ")}" fill="none" stroke="#9FB3B8" stroke-width="1.6" stroke-dasharray="5 5" stroke-linecap="round"/>`);
    }
    // segments (break on missing)
    const segments = [];
    let cur = [];
    days.forEach((d, i) => {
      if (isMissing(d)) {
        if (cur.length) segments.push(cur);
        cur = [];
      } else {
        cur.push({ i, d, v: Number(d.steps) });
      }
    });
    if (cur.length) segments.push(cur);
    segments.forEach((seg, si) => {
      if (seg.length === 1) {
        const p = seg[0];
        parts.push(`<circle cx="${x(p.i).toFixed(1)}" cy="${y(p.v).toFixed(1)}" r="4" fill="${p.d.activity_signal ? C.red : C.teal}" stroke="#fff" stroke-width="2"><title>${esc(p.d.date)} · ${HY.fmtInt(p.v)}걸음</title></circle>`);
        return;
      }
      const linePts = seg.map((p) => `${x(p.i).toFixed(1)},${y(p.v).toFixed(1)}`).join(" ");
      const areaPts = `${x(seg[0].i).toFixed(1)},${(padT + plotH).toFixed(1)} ${linePts} ${x(seg[seg.length - 1].i).toFixed(1)},${(padT + plotH).toFixed(1)}`;
      parts.push(`<polygon points="${areaPts}" fill="url(#${id}-area)" class="chart-area"/>`);
      parts.push(`<polyline points="${linePts}" fill="none" stroke="${C.teal}" stroke-width="${compact ? 2.4 : 2.8}" stroke-linejoin="round" stroke-linecap="round" pathLength="1" class="chart-line" style="animation-delay:${si * 0.12}s"/>`);
    });
    // markers
    days.forEach((d, i) => {
      if (isMissing(d)) return;
      const cx = x(i);
      const cy = y(d.steps);
      const tip = `${d.date} · ${HY.fmtInt(d.steps)}걸음${d.m != null ? " · 평소 " + HY.fmtInt(d.m) : ""}${d.activity_signal ? " · 활동량 감소 신호" : ""}${d.device_check ? " · 기기 확인" : ""}`;
      if (d.activity_signal) {
        parts.push(`<circle cx="${cx.toFixed(1)}" cy="${cy.toFixed(1)}" r="${compact ? 4.5 : 5.5}" fill="${C.red}" stroke="#fff" stroke-width="2.2"><title>${esc(tip)}</title></circle>`);
      } else if (d.device_check) {
        parts.push(`<circle cx="${cx.toFixed(1)}" cy="${cy.toFixed(1)}" r="${compact ? 4 : 5}" fill="${C.orange}" stroke="#fff" stroke-width="2"><title>${esc(tip)}</title></circle>`);
      } else if (d.activity_status === "하락 관찰") {
        parts.push(`<circle cx="${cx.toFixed(1)}" cy="${cy.toFixed(1)}" r="${compact ? 3.5 : 4.5}" fill="${C.orange}" stroke="#fff" stroke-width="2"><title>${esc(tip)}</title></circle>`);
      } else if (!compact) {
        parts.push(`<circle cx="${cx.toFixed(1)}" cy="${cy.toFixed(1)}" r="3.2" fill="${C.teal}" stroke="#fff" stroke-width="1.6"><title>${esc(tip)}</title></circle>`);
      }
    });
    if (!compact) {
      const every = n > 20 ? 5 : n > 10 ? 3 : 1;
      days.forEach((d, i) => {
        if (i % every === 0 || i === n - 1) {
          parts.push(`<text x="${x(i).toFixed(1)}" y="${H - 8}" text-anchor="middle" class="chart-tick">${esc(shortDate(d.date))}</text>`);
        }
      });
    }
    return `<svg class="chart-svg" viewBox="0 0 ${W} ${H}" role="img" aria-label="${HY.attr(opts.label || "활동량 추이 그래프")}">${parts.join("")}</svg>`;
  };

  /* --------------------------------------------------- 30일 막대 + 기준선 */
  charts.dailyBars = function (opts) {
    const days = opts.days || [];
    const height = opts.height || 250;
    const W = 780;
    const H = height;
    const padL = 48, padR = 14, padT = 18, padB = 34;
    const plotW = W - padL - padR;
    const plotH = H - padT - padB;
    if (!days.length) return `<div class="chart-empty">표시할 일별 데이터가 없어요.</div>`;
    let maxV = 0;
    days.forEach((d) => {
      if (!isMissing(d)) maxV = Math.max(maxV, Number(d.steps));
      if (d.m !== null && d.m !== undefined) maxV = Math.max(maxV, Number(d.m));
    });
    const yMax = niceMax(maxV * 1.12 || 10);
    const n = days.length;
    const slot = plotW / n;
    const barW = Math.max(4, Math.min(20, slot * 0.58));
    const y = (v) => padT + plotH - (Number(v) / yMax) * plotH;
    const id = `db${++uid}`;
    const parts = [];
    parts.push(`<defs>
      <pattern id="${id}-hatch" width="6" height="6" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">
        <rect width="6" height="6" fill="#F4F8F8"/><line x1="0" y1="0" x2="0" y2="6" stroke="${C.missing}" stroke-width="2"/>
      </pattern>
    </defs>`);
    for (let i = 0; i <= 4; i++) {
      const v = (yMax / 4) * i;
      const gy = y(v);
      parts.push(`<line x1="${padL}" y1="${gy}" x2="${W - padR}" y2="${gy}" stroke="${C.grid}" stroke-width="1"/>`);
      parts.push(`<text x="${padL - 8}" y="${gy + 4}" text-anchor="end" class="chart-tick">${HY.fmtInt(v)}</text>`);
    }
    const basePts = [];
    days.forEach((d, i) => {
      if (d.m !== null && d.m !== undefined) basePts.push(`${(padL + slot * i + slot / 2).toFixed(1)},${y(d.m).toFixed(1)}`);
    });
    if (basePts.length > 1) {
      parts.push(`<polyline points="${basePts.join(" ")}" fill="none" stroke="#9FB3B8" stroke-width="2" stroke-dasharray="5 4" stroke-linecap="round"/>`);
    }
    days.forEach((d, i) => {
      const cx = padL + slot * i + slot / 2;
      const bx = cx - barW / 2;
      const quality = d.observation_quality || "";
      const missing = isMissing(d);
      const tip = `${d.date} · ${missing ? quality || "측정 안 됨" : HY.fmtInt(d.steps) + "걸음"}${d.m != null ? " · 평소 " + HY.fmtInt(d.m) : ""}${d.activity_signal ? " · 활동량 감소 신호" : ""}${d.device_check ? " · 기기 확인" : ""}`;
      if (missing) {
        const h = Math.max(8, plotH * 0.08);
        const fill = quality === "관측 예정 아님" ? "#EEF3F4" : `url(#${id}-hatch)`;
        parts.push(`<g><title>${esc(tip)}</title><rect data-missing="1" x="${bx.toFixed(1)}" y="${(padT + plotH - h).toFixed(1)}" width="${barW.toFixed(1)}" height="${h.toFixed(1)}" rx="3" fill="${fill}" stroke="${C.missing}" stroke-width="1"/></g>`);
      } else {
        const h = Math.max(2, (Number(d.steps) / yMax) * plotH);
        let fill = C.teal;
        if (d.activity_signal) fill = C.red;
        else if (d.device_check) fill = C.orange;
        else if (d.activity_status === "하락 관찰") fill = "#F8C58F";
        else if (d.activity_status === "형성 중") fill = C.tealSoft;
        parts.push(`<g><title>${esc(tip)}</title><rect class="bar-anim" style="animation-delay:${Math.min(i * 0.018, 0.5)}s" x="${bx.toFixed(1)}" y="${(padT + plotH - h).toFixed(1)}" width="${barW.toFixed(1)}" height="${h.toFixed(1)}" rx="3" fill="${fill}"/></g>`);
      }
      const every = n > 20 ? 5 : n > 10 ? 3 : 1;
      if (i % every === 0 || i === n - 1) {
        parts.push(`<text x="${cx.toFixed(1)}" y="${H - 10}" text-anchor="middle" class="chart-tick">${esc(shortDate(d.date))}</text>`);
      }
    });
    parts.push(`<line x1="${padL}" y1="${padT + plotH}" x2="${W - padR}" y2="${padT + plotH}" stroke="#D5E0E2" stroke-width="1"/>`);
    return `<svg class="chart-svg" viewBox="0 0 ${W} ${H}" role="img" aria-label="${HY.attr(opts.label || "일별 걸음 수와 평소 기준선 막대 그래프")}">${parts.join("")}</svg>`;
  };

  /* --------------------------------------------------- 다중 라인 (실시간) */
  charts.multiLine = function (opts) {
    const series = (opts.series || []).filter((s) => s && s.points && s.points.length);
    const height = opts.height || 190;
    const W = opts.width || 780;
    const H = height;
    const padL = 48, padR = 14, padT = 16, padB = 28;
    const plotW = W - padL - padR;
    const plotH = H - padT - padB;
    if (!series.length) {
      return `<div class="chart-empty">${esc(opts.emptyText || "표시할 시계열 데이터가 없어요.")}</div>`;
    }
    let xMin = Infinity, xMax = -Infinity, yMin = Infinity, yMax = -Infinity;
    series.forEach((s) => {
      s.points.forEach((p) => {
        if (p.x < xMin) xMin = p.x;
        if (p.x > xMax) xMax = p.x;
        if (p.y < yMin) yMin = p.y;
        if (p.y > yMax) yMax = p.y;
      });
    });
    if (!isFinite(xMin)) return `<div class="chart-empty">${esc(opts.emptyText || "표시할 시계열 데이터가 없어요.")}</div>`;
    if (opts.yMin !== undefined) yMin = opts.yMin;
    else yMin = Math.min(0, yMin);
    if (opts.yMax !== undefined) yMax = opts.yMax;
    else yMax = niceMax(yMax * 1.1 || 1);
    if (yMax === yMin) yMax = yMin + 1;
    if (xMax === xMin) xMax = xMin + 1;
    const x = (v) => padL + ((v - xMin) / (xMax - xMin)) * plotW;
    const y = (v) => padT + plotH - ((v - yMin) / (yMax - yMin)) * plotH;
    const parts = [];
    for (let i = 0; i <= 3; i++) {
      const v = yMin + ((yMax - yMin) / 3) * i;
      const gy = y(v);
      parts.push(`<line x1="${padL}" y1="${gy}" x2="${W - padR}" y2="${gy}" stroke="${C.grid}" stroke-width="1"/>`);
      const label = Math.abs(yMax - yMin) < 3 ? Number(v).toFixed(2) : Number(v).toFixed(1);
      parts.push(`<text x="${padL - 8}" y="${gy + 4}" text-anchor="end" class="chart-tick">${esc(label)}</text>`);
    }
    for (let i = 0; i <= 4; i++) {
      const v = xMin + ((xMax - xMin) / 4) * i;
      const gx = x(v);
      parts.push(`<line x1="${gx}" y1="${padT}" x2="${gx}" y2="${padT + plotH}" stroke="${C.grid}" stroke-width="1" stroke-dasharray="2 4"/>`);
      const label = opts.xUnit === "sec" ? `${(v / 1000).toFixed(1)}s` : `${Number(v).toFixed(1)}${opts.xUnit || ""}`;
      parts.push(`<text x="${gx}" y="${H - 8}" text-anchor="middle" class="chart-tick">${esc(label)}</text>`);
    }
    series.forEach((s, idx) => {
      const pts = s.points.map((p) => `${x(p.x).toFixed(1)},${y(p.y).toFixed(1)}`).join(" ");
      parts.push(`<polyline points="${pts}" fill="none" stroke="${s.color || C.teal}" stroke-width="${s.width || 2.4}" stroke-linejoin="round" stroke-linecap="round" pathLength="1" class="chart-line" style="animation-delay:${idx * 0.08}s"/>`);
    });
    return `<svg class="chart-svg" viewBox="0 0 ${W} ${H}" role="img" aria-label="${HY.attr(opts.label || "시계열 그래프")}">${parts.join("")}</svg>`;
  };

  /* --------------------------------------------------- 시간대별 기준선 막대 */
  charts.hourBars = function (items) {
    const list = items || [];
    if (!list.length) return `<div class="chart-empty">시간대별 기준선 데이터가 없어요.</div>`;
    const W = 780, H = 160, padL = 44, padR = 10, padT = 12, padB = 26;
    const plotW = W - padL - padR, plotH = H - padT - padB;
    let maxV = 0;
    list.forEach((it) => { if (it.median != null) maxV = Math.max(maxV, Number(it.median)); });
    const yMax = niceMax(maxV * 1.1 || 10);
    const slot = plotW / list.length;
    const barW = Math.max(5, slot * 0.56);
    const parts = [];
    for (let i = 0; i <= 2; i++) {
      const v = (yMax / 2) * i;
      const gy = padT + plotH - (v / yMax) * plotH;
      parts.push(`<line x1="${padL}" y1="${gy}" x2="${W - padR}" y2="${gy}" stroke="${C.grid}" stroke-width="1"/>`);
      parts.push(`<text x="${padL - 8}" y="${gy + 4}" text-anchor="end" class="chart-tick">${HY.fmtInt(v)}</text>`);
    }
    list.forEach((it, i) => {
      const cx = padL + slot * i + slot / 2;
      const has = it.median != null;
      const tip = `${it.label || it.hour + "시"} · ${has ? "평소 " + HY.fmtInt(it.median) + "걸음" : "미측정"}`;
      if (has) {
        const h = Math.max(2, (Number(it.median) / yMax) * plotH);
        parts.push(`<g><title>${esc(tip)}</title><rect class="bar-anim" style="animation-delay:${i * 0.015}s" x="${(cx - barW / 2).toFixed(1)}" y="${(padT + plotH - h).toFixed(1)}" width="${barW.toFixed(1)}" height="${h.toFixed(1)}" rx="2.5" fill="${C.tealSoft}"/></g>`);
      } else {
        parts.push(`<g><title>${esc(tip)}</title><rect x="${(cx - barW / 2).toFixed(1)}" y="${padT + plotH - 3}" width="${barW.toFixed(1)}" height="3" rx="1.5" fill="${C.missing}"/></g>`);
      }
      if (i % 3 === 0) parts.push(`<text x="${cx.toFixed(1)}" y="${H - 8}" text-anchor="middle" class="chart-tick">${String(it.hour).padStart(2, "0")}</text>`);
    });
    return `<svg class="chart-svg" viewBox="0 0 ${W} ${H}" role="img" aria-label="시간대별 평소 활동량 막대 그래프">${parts.join("")}</svg>`;
  };

  /* --------------------------------------------------- 미니 추이 (목록용) */
  charts.sparkline = function (days, opts) {
    const o = opts || {};
    const list = days || [];
    const W = o.width || 132;
    const H = o.height || 38;
    const pad = 5;
    const valid = list.filter((d) => !isMissing(d));
    if (valid.length < 2) return `<span class="spark-empty">—</span>`;
    let min = Infinity, max = -Infinity;
    valid.forEach((d) => {
      min = Math.min(min, Number(d.steps));
      max = Math.max(max, Number(d.steps));
    });
    if (o.baseline != null) {
      min = Math.min(min, Number(o.baseline));
      max = Math.max(max, Number(o.baseline));
    }
    const span = max - min || 1;
    const n = list.length;
    const x = (i) => pad + (n === 1 ? 0 : (i / (n - 1)) * (W - pad * 2));
    const y = (v) => H - pad - ((v - min) / span) * (H - pad * 2);
    const segs = [];
    let cur = [];
    list.forEach((d, i) => {
      if (isMissing(d)) {
        if (cur.length) segs.push(cur);
        cur = [];
      } else cur.push({ i, d, v: Number(d.steps) });
    });
    if (cur.length) segs.push(cur);
    const parts = [];
    if (o.baseline != null) {
      const by = y(Number(o.baseline));
      parts.push(`<line x1="${pad}" y1="${by.toFixed(1)}" x2="${W - pad}" y2="${by.toFixed(1)}" stroke="#B9C8CC" stroke-width="1" stroke-dasharray="3 3"/>`);
    }
    segs.forEach((seg) => {
      if (seg.length === 1) {
        const p = seg[0];
        parts.push(`<circle cx="${x(p.i).toFixed(1)}" cy="${y(p.v).toFixed(1)}" r="2.6" fill="${p.d.activity_signal ? C.red : C.teal}"/>`);
        return;
      }
      const pts = seg.map((p) => `${x(p.i).toFixed(1)},${y(p.v).toFixed(1)}`).join(" ");
      parts.push(`<polyline points="${pts}" fill="none" stroke="${C.teal}" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" pathLength="1" class="chart-line"/>`);
    });
    list.forEach((d, i) => {
      if (isMissing(d)) return;
      if (d.activity_signal) parts.push(`<circle cx="${x(i).toFixed(1)}" cy="${y(Number(d.steps)).toFixed(1)}" r="3.4" fill="${C.red}" stroke="#fff" stroke-width="1.5"/>`);
      else if (d.device_check) parts.push(`<circle cx="${x(i).toFixed(1)}" cy="${y(Number(d.steps)).toFixed(1)}" r="3" fill="${C.orange}" stroke="#fff" stroke-width="1.5"/>`);
    });
    return `<svg class="spark" viewBox="0 0 ${W} ${H}" width="${W}" height="${H}" role="img" aria-label="${HY.attr(o.label || "최근 활동 추이")}">${parts.join("")}</svg>`;
  };

  charts.colors = C;
})();
