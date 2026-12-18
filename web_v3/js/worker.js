/* 효자신 v3 연동 웹 — 담당 복지사 화면 (실서버 연동)
 * - /elders, /map/risk, /cases, /cases/{id}, /cases/{id}/recommendations,
 *   /recommendations/{id}/review, /service-requests/{id}, /elders/{id}/score,
 *   /elders/{id}/metrics/daily, /elders/{id}/live, /welfare/services, /places/nearby, /weather/alerts
 * - 서버가 제공하지 않는 기능(안부 확인·상담 저장·알림·기기 관리)은 "준비 중"으로 표시한다.
 */
(function () {
  "use strict";
  const HY = window.HY;
  const esc = HY.esc;
  const icon = HY.icon;

  const MISSING_LABELS = {
    stride_length: "보폭(걸음 길이) 데이터",
    activity: "활동량 기준선",
    stability: "보행 안정성 지표",
    welfare_gap: "복지서비스 이용 여부",
    environment: "기상 특보",
    stance_diff_pct: "좌우 접지 시간 차이",
    stride_cv_pct: "걸음 간격 변동",
    heel_to_ball_ms: "뒤꿈치→발볼 시간",
    stride_diff_pct: "좌우 걸음 간격 차이",
    load_ratio_lr: "좌우 하중 비율",
  };
  const SECTION_LABELS = {
    target: "지원 대상",
    benefit: "지원 내용",
    apply: "신청 방법",
    criteria: "선정 기준",
    contact: "문의처",
    summary: "서비스 개요",
  };
  const REASON_OPTIONS = [
    { code: "suitable", label: "추천 적합" },
    { code: "inappropriate", label: "추천 부적절" },
    { code: "low_trust", label: "데이터 신뢰 어려움" },
    { code: "no_need", label: "지원 필요 없음" },
    { code: "other", label: "기타 (직접 입력)" },
  ];
  const NEXT_REQUEST_STATUS = {
    help_requested: "application_in_progress",
    application_in_progress: "institution_confirmed",
    institution_confirmed: "service_started",
  };
  const REQUEST_NEXT_LABEL = {
    help_requested: "신청 진행 중으로 변경",
    application_in_progress: "기관 접수 확인으로 변경",
    institution_confirmed: "이용 시작으로 변경",
  };

  function levelTone(level) {
    if (level === "high") return "bad";
    if (level === "watch") return "warn";
    if (level === "low") return "ok";
    return "muted";
  }
  function levelLabel(level) {
    const m = HY.LEVEL_LABELS[level];
    return m ? m.label : "미산출";
  }
  function sourceBadge(source) {
    if (source === "virtual") return `<span class="badge badge-source source-virtual">가상 일별 기록</span>`;
    if (source === "slipper") return `<span class="badge badge-source source-slipper">슬리퍼 실측</span>`;
    if (source === "replay") return `<span class="badge badge-source source-replay">공개 데이터 재생</span>`;
    return `<span class="badge badge-soft">${esc(source || "출처 없음")}</span>`;
  }
  function publicSourceLabel(source) {
    return HY.PUBLIC_SOURCE_LABELS[source] || source || "출처 미상";
  }
  function groupPill(item) {
    const meta = HY.GROUP_LABELS[item.group] || { label: item.group || "후보", tone: "muted" };
    return HY.pill(meta.label, meta.tone);
  }
  function confidencePill(item) {
    const level = item.data_confidence && item.data_confidence.level;
    if (level === "high") return HY.pill("데이터 신뢰 높음", "ok");
    if (level === "medium") return HY.pill("데이터 신뢰 보통", "warn");
    if (level === "low") return HY.pill("데이터 신뢰 낮음", "bad");
    return HY.pill("데이터 신뢰 미확인", "muted");
  }
  function reviewStatusPill(item) {
    const st = item.review_status || "pending";
    if (st === "approved") return HY.pill("승인 완료", "ok");
    if (st === "held") return HY.pill("보류", "warn");
    if (st === "rejected") return HY.pill("반려", "muted");
    return HY.pill("검토 대기", "info");
  }
  function requestPill(request) {
    if (!request) return HY.pill("신청 전", "muted");
    const meta = HY.REQUEST_STATUS_LABELS[request.status] || { label: request.status || "요청", tone: "info" };
    return HY.pill(meta.label, meta.tone);
  }
  function missingLabels(list) {
    return (list || []).map((k) => MISSING_LABELS[k] || k);
  }
  function scoreDisplay(score) {
    if (!score) return { label: "산출 전", tone: "muted", confirmed: false, missing: [], range: null, level: null };
    if (score.score !== null && score.score !== undefined) {
      return { label: `${score.score}점`, tone: levelTone(score.level), confirmed: true, missing: score.missing || [], range: null, level: score.level };
    }
    if (score.score_range && score.score_range.min !== null && score.score_range.max !== null) {
      return { label: `${score.score_range.min}~${score.score_range.max}점`, tone: "warn", confirmed: false, missing: score.missing || [], range: score.score_range, level: null };
    }
    return { label: "산출 전", tone: "muted", confirmed: false, missing: score.missing || [], range: null, level: null };
  }
  function caseStatusPill(status) {
    const meta = HY.CASE_STATUS_LABELS[status] || { label: status || "상태 미확인", tone: "muted" };
    return HY.pill(meta.label, meta.tone);
  }
  function collectionPill(status) {
    const meta = HY.COLLECTION_LABELS[status] || { label: status || "상태 미확인", tone: "muted" };
    return HY.pill(meta.label, meta.tone);
  }
  function trendPill(trend) {
    const meta = HY.TREND_LABELS[trend] || { label: trend || "기준선 형성 중", tone: "info" };
    return HY.pill(meta.label, meta.tone);
  }

  /* ------------------------------------------------------ activity helpers */
  function activitySummary(daily) {
    if (!daily) return { text: "활동 데이터를 불러오지 못했어요.", baseline: null, recent: null, pct: null, changeDate: null, source: null };
    const items = (daily.items || []).filter((d) => d && d.valid !== false && d.steps !== null && d.steps !== undefined);
    const baseline = daily.baseline && daily.baseline.steps !== null && daily.baseline.steps !== undefined ? Number(daily.baseline.steps) : null;
    const changeDate = daily.change_date || null;
    const recentItems = changeDate ? items.filter((d) => d.date >= changeDate) : items.slice(-7);
    const recent = recentItems.length ? recentItems.reduce((s, d) => s + Number(d.steps), 0) / recentItems.length : null;
    let pct = null;
    if (baseline && baseline > 0 && recent !== null) pct = ((baseline - recent) / baseline) * 100;
    let text = "";
    if (baseline === null) text = "아직 개인별 평소 기준선이 형성되지 않았어요.";
    else if (recent === null) text = `평소 ${HY.fmtInt(baseline)}걸음 기준이며 최근 유효한 걸음 기록이 없어요.`;
    else if (pct > 0.5) text = `평소 ${HY.fmtInt(baseline)}걸음에서 최근 ${HY.fmtNum(recent, 0)}걸음으로 ${pct.toFixed(1)}% 줄었어요.`;
    else if (pct < -0.5) text = `평소 ${HY.fmtInt(baseline)}걸음에서 최근 ${HY.fmtNum(recent, 0)}걸음으로 ${Math.abs(pct).toFixed(1)}% 늘었어요.`;
    else text = `평소 ${HY.fmtInt(baseline)}걸음과 비슷한 수준이에요.`;
    return { text, baseline, recent, pct, changeDate, source: daily.source || null };
  }

  function activityChart(daily) {
    const items = (daily && daily.items) || [];
    if (!items.length) return `<div class="chart-empty">표시할 일별 활동 데이터가 없어요.</div>`;
    const W = 660, H = 210, padL = 48, padR = 14, padT = 20, padB = 36;
    const plotW = W - padL - padR, plotH = H - padT - padB;
    const nums = items.map((d) => (d.steps === null || d.steps === undefined ? null : Number(d.steps))).filter((v) => v !== null && Number.isFinite(v));
    const baseline = daily.baseline && daily.baseline.steps !== null && daily.baseline.steps !== undefined ? Number(daily.baseline.steps) : null;
    const maxV = Math.max(1, baseline || 0, ...nums);
    const y = (v) => padT + plotH - (Math.max(0, Math.min(maxV, v)) / maxV) * plotH;
    const stepW = plotW / items.length;
    const barW = Math.max(4, Math.min(16, stepW * 0.62));
    const changeDate = daily.change_date || null;
    const bars = items
      .map((d, i) => {
        const cx = padL + stepW * i + stepW / 2;
        if (d.steps === null || d.steps === undefined || d.valid === false) {
          return `<g><rect x="${(cx - barW / 2).toFixed(1)}" y="${(padT + plotH - 5).toFixed(1)}" width="${barW.toFixed(1)}" height="5" rx="2" class="bar-missing"></rect><text x="${cx.toFixed(1)}" y="${(padT + plotH - 10).toFixed(1)}" text-anchor="middle" class="chart-missing-label">결측</text></g>`;
        }
        const v = Number(d.steps);
        const top = y(v);
        const h = Math.max(2, padT + plotH - top);
        const recent = changeDate && d.date >= changeDate;
        return `<g><rect x="${(cx - barW / 2).toFixed(1)}" y="${top.toFixed(1)}" width="${barW.toFixed(1)}" height="${h.toFixed(1)}" rx="3" class="${recent ? "bar-recent" : "bar-normal"}"><title>${esc(d.date)} · ${HY.fmtInt(v)}걸음</title></rect></g>`;
      })
      .join("");
    const grid = [0, 0.5, 1]
      .map((r) => {
        const val = maxV * r;
        const gy = y(val);
        return `<line x1="${padL}" y1="${gy.toFixed(1)}" x2="${W - padR}" y2="${gy.toFixed(1)}" class="chart-grid"></line><text x="${padL - 6}" y="${(gy + 4).toFixed(1)}" text-anchor="end" class="chart-axis">${HY.fmtInt(val)}</text>`;
      })
      .join("");
    const baseLine =
      baseline !== null
        ? `<line x1="${padL}" y1="${y(baseline).toFixed(1)}" x2="${W - padR}" y2="${y(baseline).toFixed(1)}" class="chart-baseline"></line><text x="${W - padR}" y="${(y(baseline) - 5).toFixed(1)}" text-anchor="end" class="chart-baseline-label">평소 ${HY.fmtInt(baseline)}</text>`
        : "";
    const labelIdx = [0, Math.floor((items.length - 1) / 2), items.length - 1].filter((v, i, a) => a.indexOf(v) === i);
    const xLabels = labelIdx
      .map((i) => {
        const cx = padL + stepW * i + stepW / 2;
        const d = String(items[i].date || "").slice(5).replace("-", "/");
        return `<text x="${cx.toFixed(1)}" y="${H - 10}" text-anchor="middle" class="chart-axis">${esc(d)}</text>`;
      })
      .join("");
    return `
      <div class="evidence-chart" role="img" aria-label="일별 걸음 수와 평소 기준선 그래프">
        <svg viewBox="0 0 ${W} ${H}" preserveAspectRatio="xMidYMid meet" class="evidence-svg">${grid}${bars}${baseLine}${xLabels}</svg>
        <div class="chart-legend">
          <span class="legend-item"><i style="background:#8FD9CF"></i>평소 기간 일별 걸음</span>
          <span class="legend-item"><i style="background:#F08A24"></i>변화 이후 기간</span>
          ${baseline !== null ? `<span class="legend-item"><i style="background:#3C4D60"></i>평소 기준선</span>` : ""}
          ${items.some((d) => d.steps === null || d.steps === undefined) ? `<span class="legend-item"><i class="legend-missing"></i>결측(0으로 채우지 않음)</span>` : ""}
        </div>
      </div>`;
  }

  function signalsHTML(activityChanges) {
    const signals = (activityChanges && activityChanges.signals) || [];
    if (!signals.length) return "";
    return `<div class="signal-grid">${signals
      .map((s) => {
        const before = s.before !== null && s.before !== undefined ? `${HY.fmtNum(s.before, 1)}${esc(s.unit || "")}` : "미측정";
        const after = s.after !== null && s.after !== undefined ? `${HY.fmtNum(s.after, 1)}${esc(s.unit || "")}` : "미측정";
        return `<div class="signal-item ${s.worse ? "worse" : ""}"><span>${esc(s.label || s.key)}</span><strong>${before} → ${after}</strong><em>${esc(s.period_label || "")}${s.worse ? " · 악화" : ""}</em></div>`;
      })
      .join("")}</div>`;
  }

  function scoreCardHTML(score, opts) {
    const o = opts || {};
    const disp = scoreDisplay(score);
    const components = (score && score.components) || [];
    const missing = missingLabels(disp.missing);
    const notes = (score && score.data_reliability && score.data_reliability.notes) || [];
    return `
      <div class="score-card ${o.compact ? "compact" : ""}">
        <div class="score-head">
          <div><span class="score-kicker">돌봄 필요도</span><strong class="score-big tone-${disp.tone}">${esc(disp.label)}</strong></div>
          <div class="score-pills">
            ${disp.confirmed ? HY.pill(`확정 점수 · ${levelLabel(disp.level)}`, disp.tone) : disp.range ? HY.pill("일부 정보 부족 · 가능 범위", "warn") : HY.pill("산출 전", "muted")}
            ${score && score.trend ? trendPill(score.trend) : ""}
            ${score && score.source ? sourceBadge(score.source) : ""}
          </div>
        </div>
        ${disp.confirmed ? `<p class="score-note">모든 항목이 확인되어 확정 점수로 표시해요.${score.computed_at ? ` · 산출 ${esc(HY.fmtDateTime(score.computed_at))}` : ""}</p>` : disp.range ? `<p class="score-note">일부 정보가 부족해 가능한 범위로 표시해요. 확인이 필요한 항목: ${esc(missing.join(", ") || "추가 확인 필요")}</p>` : `<p class="score-note">아직 점수를 확정할 수 없어요. 확인이 필요한 항목: ${esc(missing.join(", ") || "추가 데이터")}</p>`}
        ${components.length ? `<ul class="score-components">${components
          .map((c) => {
            const isExample = c.kind === "example_input";
            const pts = c.min_points !== undefined && c.max_points !== undefined ? (c.min_points === c.max_points ? `${c.min_points}점` : `${c.min_points}~${c.max_points}점`) : c.points !== undefined ? `${c.points}점` : "";
            return `<li class="${isExample ? "example" : ""}"><div><strong>${esc(isExample ? "예시 입력" : c.key || c.kind || "항목")}</strong>${pts ? `<span>${esc(pts)}</span>` : ""}</div><p>${esc(c.note || c.evidence || "")}</p></li>`;
          })
          .join("")}</ul>` : ""}
        ${missing.length ? `<div class="missing-box"><strong>${icon("info", 14)}확인이 필요한 항목</strong><ul class="bullet-list">${missing.map((m) => `<li>${esc(m)}</li>`).join("")}</ul></div>` : ""}
        ${notes.length ? `<p class="fine-print">${icon("info", 13)}${esc(notes.join(" "))}</p>` : ""}
      </div>`;
  }

  /* ------------------------------------------------------ live sensor */
  function latestValue(arr) {
    if (!Array.isArray(arr)) return null;
    for (let i = arr.length - 1; i >= 0; i--) {
      const v = arr[i];
      if (v !== null && v !== undefined && Number.isFinite(Number(v))) return Number(v);
    }
    return null;
  }
  function pressureColor(v) {
    if (v === null || v === undefined) return "#cbdde0";
    if (v >= 4095) return "#e5484d";
    const r = v / 4095;
    if (r < 0.02) return "#cbdde0";
    if (r < 0.35) return "#8fd9cf";
    if (r < 0.65) return "#0e9f8e";
    if (r < 0.85) return "#f08a24";
    return "#e5484d";
  }
  function footPressureHTML(live) {
    const sides = [
      { key: "L", label: "왼발" },
      { key: "R", label: "오른발" },
    ];
    return `<div class="pressure-feet">${sides
      .map((side) => {
        const data = live && live[side.key];
        const heel = data ? latestValue(data.heel) : null;
        const ball = data ? latestValue(data.ball) : null;
        const parts = [
          { label: "뒤꿈치", v: heel },
          { label: "발볼", v: ball },
        ];
        return `<div class="pressure-foot ${data ? "" : "missing"}">
          <div class="pressure-foot-head"><strong>${side.label}</strong>${data ? HY.pill("수신 중", "ok") : HY.pill("미수신", "muted")}</div>
          ${parts
            .map((p) => {
              const has = p.v !== null && p.v !== undefined;
              const pct = has ? Math.max(2, Math.min(100, (p.v / 4095) * 100)) : 0;
              return `<div class="pressure-part"><span>${p.label}</span><div class="pressure-bar"><i style="width:${pct.toFixed(1)}%;background:${pressureColor(p.v)}"></i></div><strong>${has ? `${HY.fmtInt(p.v)}${p.v >= 4095 ? " · 포화" : ""}` : "미수신"}</strong></div>`;
            })
            .join("")}
        </div>`;
      })
      .join("")}</div>`;
  }

  function liveSectionHTML(live, liveError, elder) {
    if (liveError) return `<div class="blocked-card"><strong>${icon("alert", 18)}실시간 센서 상태를 불러오지 못했어요</strong><p>${esc(liveError)}</p></div>`;
    if (!live) return `<div class="loading-block"><span class="spinner"></span>실시간 센서 상태를 불러오는 중…</div>`;
    const received = !!live.received_at;
    const quality = live.quality || {};
    const ref = live.reference_analysis || null;
    const lOk = !!(live.L && Array.isArray(live.L.heel) && live.L.heel.length);
    const rOk = !!(live.R && Array.isArray(live.R.heel) && live.R.heel.length);
    let stateText = "미수신";
    let stateTone = "muted";
    if (received) {
      if (ref && ref.label_ko) {
        stateText = `모델 참고값(미검증): ${ref.label_ko}`;
        stateTone = "info";
      } else if (lOk || rOk) {
        stateText = lOk && rOk ? "양발 수신 중" : lOk ? "왼발만 수신 중" : "오른발만 수신 중";
        stateTone = "ok";
      } else {
        stateText = "최근 3초 수신 없음";
        stateTone = "warn";
      }
    }
    const holdReasons = quality.hold_reasons || [];
    return `
      <div class="live-grid">
        <div class="live-state-card">
          <div class="live-state-head"><span class="live-state-kicker">현재 활동·수신 상태</span>${HY.pill(stateText, stateTone)}</div>
          <div class="detail-facts">
            <div><span>수신 시각</span><strong>${esc(live.received_at ? HY.fmtDateTime(live.received_at) : "없음(미수신)")}</strong></div>
            <div><span>출처</span><strong>${sourceBadge(live.source)}</strong></div>
            <div><span>표시 주기·구간</span><strong>${esc(live.hz)}Hz · 최근 ${esc(live.window_s)}초</strong></div>
            <div><span>수집 품질</span><strong>${esc(quality.status || "—")}</strong></div>
          </div>
          ${!received ? `<div class="inline-warn" role="status">${icon("clock", 18)}<div><strong>아직 실측 수신 데이터가 없어요 (미수신)</strong><span><code>/live.received_at</code>이 null이면 L/R 값이 null이어도 정상이며, 0걸음이나 활동 감소로 해석하지 않아요.</span></div></div>` : ""}
          ${ref ? `<div class="inline-info" role="status">${icon("info", 18)}<div><strong>${ref.reference_only ? "모델 참고값(미검증)" : "활동 상태"}${ref.label_ko ? ` · ${esc(ref.label_ko)}` : ""}</strong><span>${esc(ref.note || (ref.reason ? `사유: ${ref.reason}` : "참고 전용 값이며 점수·추천 근거로 사용하지 않아요."))}</span></div></div>` : ""}
          ${live.deviation === null || live.deviation === undefined ? `<p class="fine-print">${icon("info", 13)}평소 걸음을 아직 학습하지 않았습니다 (판정 보류). 실측 검증 전 좌우 비교·추천 근거로 사용하지 않아요.</p>` : `<p class="fine-print">${icon("info", 13)}평소 대비 편차 판정이 제공됐어요.</p>`}
          ${holdReasons.length ? `<p class="fine-print">${icon("info", 13)}판정 보류 사유: ${esc(holdReasons.join(", "))}</p>` : ""}
        </div>
        <div class="live-pressure-card">
          <div class="live-state-head"><span class="live-state-kicker">좌우 슬리퍼 압력 (FSR 원값 0~4095)</span>${received ? HY.pill(lOk && rOk ? "양발 수신" : lOk || rOk ? "한쪽만 수신" : "최근 3초 없음", lOk && rOk ? "ok" : "warn") : HY.pill("미수신", "muted")}</div>
          ${footPressureHTML(received ? live : null)}
          <p class="fine-print">${icon("info", 13)}수신이 없으면 압력 값을 만들지 않고 ‘미수신’으로 표시해요. 4095는 포화 원값 그대로 표시해요.</p>
        </div>
      </div>
      <div class="gyro-box">
        <strong>${icon("radio", 16)}자이로센서 변화</strong>
        <p>현재 백엔드 <code>/elders/{id}/live</code> 응답에는 자이로 시계열이 포함되지 않아 변화 그래프를 표시할 수 없어요(미제공). 압력(FSR) 수신 상태와 수집 품질만 실제 값으로 표시해요.</p>
      </div>`;
  }

  /* ------------------------------------------------------ evidence helpers */
  function quoteList(item) {
    const quotes = Array.isArray(item.quotes) ? item.quotes : [];
    if (quotes.length) {
      return quotes.map((q) => ({
        text: HY.decodeEntities(q.quote || ""),
        section: q.section || "",
        source: q.source || item.source,
        fetched_at: q.fetched_at || (item.cited_from && item.cited_from.fetched_at),
        title: item.name,
      }));
    }
    const evidence = Array.isArray(item.evidence) ? item.evidence : [];
    return evidence
      .filter((e) => e && typeof e.content === "string" && e.content.trim())
      .map((e) => ({
        text: HY.decodeEntities(e.content),
        section: e.section || "",
        source: e.source || item.source,
        fetched_at: e.fetched_at || (item.cited_from && item.cited_from.fetched_at),
        title: e.title || item.name,
      }));
  }

  function canApproveItem(item) {
    if (item.group === "excluded") return { ok: false, reason: item.group_reason || "추천 제외 대상이어서 승인할 수 없어요." };
    const level = item.data_confidence && item.data_confidence.level;
    if (level !== "high") return { ok: false, reason: "데이터 신뢰도가 충분한 추천만 승인할 수 있어요." };
    if (item.kind === "service" && quoteList(item).length === 0) return { ok: false, reason: "공공데이터 원문 인용이 없는 추천은 승인할 수 없어요." };
    return { ok: true, reason: "" };
  }

  function reasonText(draft) {
    const opt = REASON_OPTIONS.find((o) => o.code === draft.reasonCode);
    const parts = [];
    if (opt && draft.reasonCode !== "other") parts.push(opt.label);
    if (draft.reasonText && draft.reasonText.trim()) parts.push(draft.reasonText.trim());
    return parts.join(" · ");
  }

  /* ================================================================ view */
  HY.views.worker = {
    async mount(root, route) {
      const account = HY.state.account || {};
      let currentRoute = route || { params: { page: "today" } };
      let destroyed = false;
      let today = { loading: false, elders: null, cases: null, scores: {}, risk: null, live9: null, error: "", riskError: "", live9Error: "", casesError: "" };
      let elderCache = {};
      let caseCache = {};
      let review = { cases: null, summaries: {}, selectedCaseId: null, caseData: null, recs: null, elder: null, daily: null, score: null, loading: false, error: "", casesError: "" };
      let drafts = {};
      let reviewFilter = "all";
      let reviewBusy = false;
      let reviewNotice = "";
      let reviewError = "";
      let requests = { loading: false, items: null, error: "" };
      let toolsResult = { title: "", text: "", tone: "info" };
      let toolsStatus = null;
      let refreshTimer = null;
      let lastHash = {};
      const FALL_LOCAL_KEY = "hyojasin_fall_worker_local_v1";
      let fallState = { items: [], urgentCount: 0, error: "", unavailable: false, loading: false, lastHash: "", initialized: false };
      let fallRag = {};
      let fallBusy = {};
      let fallLocal = loadFallLocal();
      let notifState = { items: [], unread: 0, error: "", open: false, loading: false, initialized: false, lastHash: "" };
      let fallPoll = null;

      function loadFallLocal() {
        try {
          const raw = JSON.parse(localStorage.getItem(FALL_LOCAL_KEY) || "{}");
          return raw && typeof raw === "object" ? raw : {};
        } catch (e) { return {}; }
      }
      function saveFallLocal() {
        try { localStorage.setItem(FALL_LOCAL_KEY, JSON.stringify(fallLocal)); } catch (e) { /* ignore */ }
      }

      root.innerHTML = `
        <div class="worker-shell worker-v3">
          <aside class="sidebar">
            <div class="sidebar-brand">
              <span class="logo-mark sm">${icon("logo", 22)}</span>
              <div class="sidebar-brand-text"><strong>효자신</strong><span>복지사 업무 · v3 실서버</span></div>
            </div>
            <nav class="side-nav" aria-label="복지사 메뉴">
              <p class="side-label">업무</p>
              <button type="button" class="side-link" data-nav="today">${icon("home", 19)}<span>오늘</span><span class="nav-count" id="nav-fall-count" hidden></span></button>
              <button type="button" class="side-link" data-nav="review">${icon("spark", 19)}<span>AI 추천 검토</span><span class="nav-count" id="nav-review-count" hidden></span></button>
              <button type="button" class="side-link" data-nav="requests">${icon("handHeart", 19)}<span>신청 도움 요청</span><span class="nav-count" id="nav-request-count" hidden></span></button>
              <button type="button" class="side-link" data-nav="cases">${icon("folder", 19)}<span>케이스</span></button>
              <p class="side-label">시연</p>
              <button type="button" class="side-link" data-nav="tools">${icon("sliders", 19)}<span>시연 도구</span></button>
            </nav>
            <div class="sidebar-foot">
              <div class="side-account">
                <span class="avatar avatar-social_worker">복</span>
                <div><strong>${esc(account.display_name || "담당 복지사")}</strong><span>${esc(account.username || "")} · 담당 복지사</span></div>
              </div>
              <button type="button" class="icon-btn ghost" data-action="logout" aria-label="로그아웃">${icon("logout", 18)}</button>
            </div>
          </aside>
          <div class="worker-body">
            <header class="worker-topbar">
              <div class="topbar-title"><h1 id="worker-title">오늘</h1><p id="worker-sub"></p></div>
              <div class="topbar-right">
                <span class="worker-fall-topbar">
                  <button type="button" class="btn btn-danger btn-sm" id="worker-fall-jump" hidden>${icon("siren", 15)}낙상 의심 <span id="worker-fall-count">0</span></button>
                  ${HY.fall.soundToggleHTML()}
                  <button type="button" class="icon-btn" id="worker-bell" aria-label="알림 보기" style="position:relative">${icon("bell", 19)}<span class="notif-count" id="worker-bell-count" hidden></span></button>
                </span>
                <span class="badge badge-demo" id="worker-mode-badge">실서버 연동</span>
                <button type="button" class="icon-btn" id="worker-refresh" aria-label="새로고침">${icon("refresh", 19)}</button>
              </div>
              <div class="notif-panel" id="worker-notif-panel" hidden></div>
            </header>
            <main id="worker-main" class="worker-main"></main>
          </div>
        </div>`;

      const main = root.querySelector("#worker-main");
      const titleEl = root.querySelector("#worker-title");
      const subEl = root.querySelector("#worker-sub");
      const navReviewCount = root.querySelector("#nav-review-count");
      const navRequestCount = root.querySelector("#nav-request-count");
      const navFallCount = root.querySelector("#nav-fall-count");
      const fallJumpBtn = root.querySelector("#worker-fall-jump");
      const fallCountEl = root.querySelector("#worker-fall-count");
      const bellBtn = root.querySelector("#worker-bell");
      const bellCount = root.querySelector("#worker-bell-count");
      const notifPanel = root.querySelector("#worker-notif-panel");
      HY.fall.bindSoundToggle(root);
      root.querySelector('[data-action="logout"]').addEventListener("click", () => HY.logout());
      HY.qsa("[data-nav]", root).forEach((btn) => {
        btn.addEventListener("click", () => {
          const nav = btn.dataset.nav;
          const hash = nav === "today" ? "#/worker" : nav === "review" ? "#/worker/review" : nav === "requests" ? "#/worker/requests" : nav === "cases" ? "#/worker/cases" : "#/worker/tools";
          HY.go(hash);
        });
      });
      root.querySelector("#worker-refresh").addEventListener("click", () => {
        lastHash = {};
        refreshCurrent(true);
        loadFallEvents(true);
        HY.toast("화면을 새로고침했어요.", "info");
      });
      if (fallJumpBtn) fallJumpBtn.addEventListener("click", scrollToFallCard);
      if (bellBtn) bellBtn.addEventListener("click", () => {
        notifState.open = !notifState.open;
        updateFallChrome();
        if (notifState.open) loadFallEvents(true);
      });
      function onDocumentClick(ev) {
        if (!notifState.open) return;
        if (notifPanel && notifPanel.contains(ev.target)) return;
        if (bellBtn && bellBtn.contains(ev.target)) return;
        notifState.open = false;
        updateFallChrome();
      }
      document.addEventListener("click", onDocumentClick);

      function pageOf() {
        return (currentRoute.params && currentRoute.params.page) || "today";
      }
      function captureFocus() {
        const el = document.activeElement;
        if (!el || !root.contains(el) || !el.dataset || !el.dataset.focusKey) return null;
        const sel = typeof el.selectionStart === "number" ? [el.selectionStart, el.selectionEnd] : null;
        return { key: el.dataset.focusKey, sel };
      }
      function restoreFocus(f) {
        if (!f) return;
        const el = root.querySelector(`[data-focus-key="${f.key}"]`);
        if (!el) return;
        try {
          el.focus({ preventScroll: true });
          if (f.sel && typeof el.setSelectionRange === "function") el.setSelectionRange(f.sel[0], f.sel[1]);
        } catch (e) {
          /* ignore */
        }
      }

      function updateChrome() {
        const page = pageOf();
        const titles = {
          today: ["오늘", "실서버 대상자·지역 위험도·우선 확인 대상"],
          elder: ["대상자 상세", "활동 변화·보행 안정성·돌봄 필요도·실시간 센서"],
          case: ["케이스", "케이스 상세·추천·신청 연계"],
          review: ["AI 추천 검토", "실서버 추천 서비스·근거 원문·승인/보류/반려"],
          requests: ["신청 도움 요청", "보호자 요청 확인·진행 상태 관리"],
          cases: ["케이스", "대상자별 케이스 목록"],
          tools: ["시연 도구", "실서버 연동 확인·발표 시나리오"],
        };
        const t = titles[page] || titles.today;
        titleEl.textContent = t[0];
        subEl.textContent = t[1];
        HY.qsa("[data-nav]", root).forEach((btn) => {
          const nav = btn.dataset.nav;
          const active = nav === page || (page === "elder" && nav === "today") || (page === "case" && nav === "cases") || (page === "review" && nav === "review");
          btn.classList.toggle("active", active);
        });
        if (review.summaries && Object.keys(review.summaries).length) {
          const pending = Object.values(review.summaries).reduce((n, s) => n + (s.pending || 0), 0);
          navReviewCount.hidden = pending === 0;
          navReviewCount.textContent = String(pending);
        } else {
          navReviewCount.hidden = true;
        }
        if (requests.items) {
          navRequestCount.hidden = requests.items.length === 0;
          navRequestCount.textContent = String(requests.items.length);
        } else {
          navRequestCount.hidden = true;
        }
      }

      /* ------------------------------------------- 실시간 낙상 의심·알림 */
      function updateFallChrome() {
        const urgent = fallState.urgentCount || (fallState.items || []).filter((e) => e.status !== "resolved").length;
        if (fallJumpBtn) fallJumpBtn.hidden = urgent === 0;
        if (fallCountEl) fallCountEl.textContent = String(urgent);
        if (navFallCount) {
          navFallCount.hidden = urgent === 0;
          navFallCount.textContent = String(urgent);
        }
        if (bellCount) {
          bellCount.hidden = !notifState.unread;
          bellCount.textContent = String(notifState.unread || 0);
        }
        if (bellBtn) bellBtn.setAttribute("aria-label", notifState.unread ? `알림 ${notifState.unread}개 읽지 않음` : "알림 보기");
        if (notifState.open) renderNotifPanel();
        else if (notifPanel) notifPanel.hidden = true;
      }

      function renderNotifPanel() {
        if (!notifPanel) return;
        if (!notifState.open) {
          notifPanel.hidden = true;
          return;
        }
        notifPanel.hidden = false;
        notifPanel.innerHTML = `<div class="notif-panel-head" style="display:flex;justify-content:space-between;align-items:center;gap:8px"><span>실시간 인앱 알림</span>${notifState.unread ? `<button type="button" class="btn btn-ghost btn-sm" data-fall-notif-read-all>모두 읽음</button>` : ""}</div>${HY.fall.notificationsHTML(notifState.items, notifState.unread, { id: "worker-notif-list", error: notifState.error })}`;
        HY.qsa("[data-fall-notif-read]", notifPanel).forEach((btn) => btn.addEventListener("click", () => markNotificationsRead([Number(btn.dataset.fallNotifRead)])));
        const allBtn = notifPanel.querySelector("[data-fall-notif-read-all]");
        if (allBtn) allBtn.addEventListener("click", () => markNotificationsRead(notifState.items.filter((i) => !i.read_at).map((i) => i.id)));
        HY.qsa("[data-fall-notif-case]", notifPanel).forEach((btn) => btn.addEventListener("click", () => {
          notifState.open = false;
          updateFallChrome();
          HY.go(`#/worker/case/${btn.dataset.fallNotifCase}`);
        }));
      }

      async function loadFallEvents(silent) {
        if (fallState.loading) return;
        fallState.loading = true;
        const [fRes, nRes] = await Promise.allSettled([HY.api("/fall-events?active=true"), HY.api("/notifications")]);
        fallState.loading = false;
        if (destroyed) return;
        let fallChanged = false;
        let notifChanged = false;
        if (fRes.status === "fulfilled") {
          const items = (fRes.value && fRes.value.items) || [];
          const urgent = Number((fRes.value && fRes.value.urgent_count) || 0);
          const hash = JSON.stringify({ items, urgent });
          if (hash !== fallState.lastHash) {
            fallState.items = items;
            fallState.urgentCount = urgent;
            fallState.error = "";
            fallState.unavailable = false;
            fallState.lastHash = hash;
            fallChanged = true;
          }
          const first = !fallState.initialized;
          items.forEach((ev) => {
            const key = HY.fall.seenKey("fall", ev.id, ev.status);
            if (!HY.fall.hasSeen(key)) {
              HY.fall.markSeen(key);
              if (!first) {
                HY.fall.beep();
                HY.toast(`낙상 의심 · ${ev.alias || "대상자"} 님 확인 필요`, "error");
              }
            }
          });
          fallState.initialized = true;
        } else {
          const reason = fRes.reason;
          if (reason && (reason.status === 404 || reason.code === "NOT_FOUND")) {
            if (!fallState.unavailable) {
              fallState.unavailable = true;
              fallState.error = "";
              fallChanged = true;
            }
          } else {
            const err = HY.errorText(reason);
            if (fallState.error !== err) {
              fallState.error = err;
              fallChanged = true;
            }
          }
        }
        if (nRes.status === "fulfilled") {
          const items = (nRes.value && nRes.value.items) || [];
          const unread = Number((nRes.value && nRes.value.unread) || 0);
          const hash = JSON.stringify({ items, unread });
          if (hash !== notifState.lastHash) {
            notifState.items = items;
            notifState.unread = unread;
            notifState.error = "";
            notifState.lastHash = hash;
            notifChanged = true;
          }
          const first = !notifState.initialized;
          items.forEach((item) => {
            const key = HY.fall.seenKey("notif", item.id);
            if (!HY.fall.hasSeen(key)) {
              HY.fall.markSeen(key);
              if (!first && !item.read_at) {
                const isFall = /낙상/.test(item.title || "") || /낙상/.test(item.body || "");
                if (!isFall) {
                  HY.fall.beep();
                  HY.toast(item.title || "새 알림이 도착했어요.", item.kind === "checkin_request" ? "warn" : "info");
                }
              }
            }
          });
          notifState.initialized = true;
        } else {
          const err = HY.errorText(nRes.reason);
          if (notifState.error !== err) {
            notifState.error = err;
            notifChanged = true;
          }
        }
        if (fallChanged || notifChanged) {
          updateFallChrome();
          if (fallChanged && pageOf() === "today") renderToday();
        }
        void silent;
      }

      async function markNotificationsRead(ids) {
        const clean = (ids || []).map(Number).filter((n) => Number.isInteger(n) && n > 0);
        if (!clean.length) return;
        try {
          await HY.api("/notifications/read", { method: "POST", body: { ids: clean } });
          await loadFallEvents(true);
        } catch (err) {
          HY.toast(HY.errorText(err), "error");
        }
      }

      async function requestFallRag(eventId) {
        if (fallBusy[eventId] && fallBusy[eventId].rag) return;
        fallBusy[eventId] = Object.assign({}, fallBusy[eventId], { rag: true });
        if (pageOf() === "today") renderToday();
        try {
          const res = await HY.api(`/fall-events/${encodeURIComponent(eventId)}/rag-candidates`, { method: "POST", body: {} });
          fallRag[eventId] = res;
          HY.toast(res && res.rag_status === "ok" ? "관련 복지서비스 후보를 찾았어요." : "추천 후보 생성에 실패했어요. 알림 상태는 유지돼요.", res && res.rag_status === "ok" ? "success" : "warn");
        } catch (err) {
          fallRag[eventId] = { rag_status: "failed", error: HY.errorText(err) };
          HY.toast(HY.errorText(err), "error");
        } finally {
          fallBusy[eventId] = Object.assign({}, fallBusy[eventId], { rag: false });
          if (!destroyed) {
            if (pageOf() === "today") renderToday();
            await loadFallEvents(true);
          }
        }
      }

      async function resolveFallEvent(eventId) {
        if (fallBusy[eventId] && fallBusy[eventId].resolve) return;
        let note = "";
        const modalPromise = HY.modal({
          title: "낙상 의심 건을 처리 완료할까요?",
          body: `<p>처리 완료로 저장하면 활성 긴급 목록에서 사라져요.</p><label class="field"><span>처리 메모 (선택)</span><textarea class="input textarea" id="fall-resolve-note" rows="2" maxlength="500" placeholder="예: 보호자 통화 확인, 이상 없음"></textarea></label>`,
          confirmLabel: "처리 완료",
          cancelLabel: "취소",
          tone: "primary",
        });
        const ta = document.getElementById("fall-resolve-note");
        if (ta) ta.addEventListener("input", () => { note = ta.value; });
        const ok = await modalPromise;
        if (!ok) return;
        fallBusy[eventId] = Object.assign({}, fallBusy[eventId], { resolve: true });
        if (pageOf() === "today") renderToday();
        try {
          await HY.api(`/fall-events/${encodeURIComponent(eventId)}/resolve`, { method: "POST", body: note.trim() ? { note: note.trim() } : {} });
          HY.toast("처리 완료로 저장했어요.", "success");
          await loadFallEvents(true);
        } catch (err) {
          HY.toast(HY.errorText(err), "error");
        } finally {
          fallBusy[eventId] = Object.assign({}, fallBusy[eventId], { resolve: false });
          if (!destroyed && pageOf() === "today") renderToday();
        }
      }

      function bindFallEvents() {
        HY.qsa("[data-fall-ack]", main).forEach((btn) => btn.addEventListener("click", () => {
          const id = btn.dataset.fallAck;
          fallLocal[id] = Object.assign({}, fallLocal[id], { ack: !(fallLocal[id] && fallLocal[id].ack) });
          saveFallLocal();
          render();
        }));
        HY.qsa("[data-fall-contact]", main).forEach((btn) => btn.addEventListener("click", () => {
          const id = btn.dataset.fallContact;
          fallLocal[id] = Object.assign({}, fallLocal[id], { contact: !(fallLocal[id] && fallLocal[id].contact) });
          saveFallLocal();
          render();
        }));
        HY.qsa("[data-fall-rag]", main).forEach((btn) => btn.addEventListener("click", () => requestFallRag(btn.dataset.fallRag)));
        HY.qsa("[data-fall-resolve]", main).forEach((btn) => btn.addEventListener("click", () => resolveFallEvent(btn.dataset.fallResolve)));
        HY.qsa("[data-fall-map]", main).forEach((btn) => btn.addEventListener("click", () => {
          const ev = (fallState.items || []).find((e) => String(e.id) === String(btn.dataset.fallMap));
          if (ev) HY.fall.openMap(ev.location);
        }));
        HY.qsa("[data-fall-open-case]", main).forEach((btn) => btn.addEventListener("click", () => HY.go(`#/worker/case/${btn.dataset.fallOpenCase}`)));
      }

      function scrollToFallCard() {
        if (pageOf() !== "today") {
          HY.go("#/worker");
          window.setTimeout(() => {
            const el = root.querySelector(".fall-urgent-card");
            if (el) el.scrollIntoView({ behavior: "smooth", block: "start" });
          }, 140);
          return;
        }
        const el = root.querySelector(".fall-urgent-card");
        if (el) el.scrollIntoView({ behavior: "smooth", block: "start" });
      }

      /* ------------------------------------------------------ today */
      async function loadToday(silent) {
        if (today.loading) return;
        today.loading = true;
        if (!silent) {
          today.error = "";
          today.riskError = "";
          today.live9Error = "";
          today.casesError = "";
        }
        const [eRes, rRes, cRes, lRes] = await Promise.allSettled([
          HY.api("/elders?sort=care_score"),
          HY.api("/map/risk"),
          HY.api("/cases"),
          HY.api("/elders/9/live"),
        ]);
        if (eRes.status === "fulfilled") today.elders = (eRes.value && eRes.value.items) || [];
        else today.error = HY.errorText(eRes.reason);
        if (rRes.status === "fulfilled") today.risk = (rRes.value && rRes.value.items) || [];
        else today.riskError = HY.errorText(rRes.reason);
        if (cRes.status === "fulfilled") today.cases = (cRes.value && cRes.value.items) || [];
        else today.casesError = HY.errorText(cRes.reason);
        if (lRes.status === "fulfilled") today.live9 = lRes.value;
        else today.live9Error = HY.errorText(lRes.reason);
        const elders = today.elders || [];
        const scoreResults = await Promise.allSettled(elders.map((e) => HY.api(`/elders/${e.id}/score`)));
        scoreResults.forEach((res, i) => {
          if (res.status === "fulfilled") today.scores[elders[i].id] = res.value;
        });
        today.loading = false;
        if (!destroyed) {
          const hash = JSON.stringify({ e: today.elders, c: today.cases, r: today.risk, l: today.live9, s: today.scores });
          if (!silent || lastHash.today !== hash) {
            lastHash.today = hash;
            render();
          }
        }
      }

      function priorityOf(elder, caseItem, score) {
        const disp = scoreDisplay(score);
        if (elder.sos) return { group: 1, label: "긴급 도움 요청", tone: "bad", detail: "긴급 도움 요청이 접수되어 있어요." };
        if (caseItem && !["closed", "resolved"].includes(caseItem.status)) {
          return { group: 1, label: "미해결 이관", tone: "warn", detail: `케이스 #${caseItem.id} · ${caseItem.trigger || "확인 필요"}` };
        }
        if (caseItem && (caseItem.pending_checkins || 0) > 0) {
          return { group: 2, label: "자동 안부 확인 필요", tone: "warn", detail: `대기 중인 안부 확인 ${caseItem.pending_checkins}건` };
        }
        if (disp.confirmed) return { group: 3, label: "확정 점수 높음", tone: disp.tone, detail: `확정 ${disp.label} · ${levelLabel(disp.level)}` };
        if (disp.range) return { group: 4, label: "부분 점수 상한 높음", tone: "warn", detail: `가능 범위 ${disp.label}` };
        if (elder.trend === "forming") return { group: 5, label: "기준선 형성 중", tone: "info", detail: "평소 활동 기준선을 쌓는 중이에요." };
        return { group: 6, label: "수집 확인 필요", tone: "muted", detail: "수신 상태를 확인해 주세요." };
      }

      function renderToday() {
        if (!today.elders && !today.error && !today.loading) {
          loadToday(false);
          main.innerHTML = `<div class="loading-block"><span class="spinner"></span>실서버 대상자 목록을 불러오는 중…</div>`;
          return;
        }
        if (!today.elders && !today.error) {
          main.innerHTML = `<div class="loading-block"><span class="spinner"></span>실서버 대상자 목록을 불러오는 중…</div>`;
          return;
        }
        const list = today.elders || [];
        const caseByElder = {};
        (today.cases || []).forEach((c) => {
          if (!caseByElder[c.elder_id] || String(c.opened_at) > String(caseByElder[c.elder_id].opened_at)) caseByElder[c.elder_id] = c;
        });
        const rows = list
          .map((e) => {
            const c = caseByElder[e.id] || null;
            const score = today.scores[e.id] || null;
            const p = priorityOf(e, c, score);
            return { e, c, score, p };
          })
          .sort((a, b) => {
            if (a.p.group !== b.p.group) return a.p.group - b.p.group;
            if (a.p.group === 3) return (b.score.score || 0) - (a.score.score || 0);
            if (a.p.group === 4) return ((b.score.score_range && b.score.score_range.max) || 0) - ((a.score.score_range && a.score.score_range.max) || 0);
            if (a.p.group === 1) return String(b.c ? b.c.opened_at : "").localeCompare(String(a.c ? a.c.opened_at : "")) || a.e.id - b.e.id;
            return a.e.id - b.e.id;
          });
        const urgentCount = rows.filter((r) => r.p.group === 1).length;
        const checkinCount = rows.filter((r) => r.p.group === 2).length;
        const confirmedCount = rows.filter((r) => r.p.group === 3).length;
        const formingCount = rows.filter((r) => r.p.group >= 5).length;
        const riskItems = today.risk || [];
        const activeCases = today.cases || [];
        const fallItems = (fallState.items || []).filter((ev) => ev.status !== "resolved");
        const fallHTML = fallState.error
          ? `<div class="blocked-card" role="alert"><strong>${icon("alert", 18)}낙상 의심 알림을 불러오지 못했어요</strong><p>${esc(fallState.error)}</p></div>`
          : fallItems.length
            ? `<div class="fall-section">${fallItems.map((ev) => HY.fall.workerCardHTML(ev, { local: fallLocal[ev.id] || {}, busy: fallBusy[ev.id] || {}, ragResult: fallRag[ev.id] || null })).join("")}</div>`
            : fallState.unavailable
              ? `<div class="callout callout-soft" role="note">${icon("info", 16)}<div><strong>낙상 의심 알림</strong><p>이 서버에는 낙상 의심 API가 아직 반영되지 않았어요. 백엔드 재기동 후 표시돼요.</p></div></div>`
              : "";
        main.innerHTML = `
          <div class="today-page">
            ${fallHTML}
            <div class="callout callout-soft">${icon("info", 16)}<div><strong>실서버 연동 데이터</strong><p>대상자·지역 위험도·케이스·돌봄 필요도·실시간 수신은 신규 백엔드(v3) 실서버 응답이에요. 활동 데이터가 가상 일별 기록인 경우 ‘가상 일별 기록’ 배지로 구분해요.</p></div></div>
            <div class="kpi-row v3-kpi-row">
              <div class="kpi"><span class="kpi-ico">${icon("users", 22)}</span><div class="kpi-text"><span>전체 대상자</span><strong>${list.length}<small>명</small></strong></div></div>
              <div class="kpi"><span class="kpi-ico">${icon("siren", 22)}</span><div class="kpi-text"><span>긴급·미해결 이관</span><strong>${urgentCount}<small>명</small></strong></div></div>
              <div class="kpi"><span class="kpi-ico">${icon("heart", 22)}</span><div class="kpi-text"><span>자동 안부 확인 필요</span><strong>${checkinCount}<small>명</small></strong></div></div>
              <div class="kpi"><span class="kpi-ico">${icon("barChart", 22)}</span><div class="kpi-text"><span>확정 점수 대상</span><strong>${confirmedCount}<small>명</small></strong></div></div>
            </div>
            <section class="panel">
              <div class="panel-head"><div><h3>우선 확인 대상자</h3><p>긴급 도움·미해결 이관 → 자동 안부 확인 필요 → 확정 점수 높은 순 → 부분 점수 상한 높은 순 → 기준선 형성 중·수집 확인 필요 순으로 정렬해요.</p></div></div>
              ${today.error ? `<div class="blocked-card"><strong>${icon("alert", 18)}대상자 목록을 불러오지 못했어요</strong><p>${esc(today.error)}</p><button type="button" class="btn btn-ghost" data-retry-today>${icon("refresh", 16)}다시 불러오기</button></div>` : `<div class="elder-list-v3">${rows.map(({ e, c, score, p }) => {
                const disp = scoreDisplay(score);
                const livePill = e.id === 9
                  ? (today.live9Error ? HY.pill("수신 조회 실패", "bad") : today.live9 && today.live9.received_at ? HY.pill("실측 수신 중", "ok") : HY.pill("실측 미수신", "muted"))
                  : collectionPill(e.collection && e.collection.status);
                return `<button type="button" class="elder-row-v3 priority-row" data-open-elder="${e.id}" data-focus-key="elder-${e.id}">
                  <span class="avatar avatar-elder">${esc((e.alias || "?").replace(/^어르신\s*/, "").slice(0, 1) || "?")}</span>
                  <span class="elder-row-main"><strong>${esc(e.alias)}</strong><span>${esc(HY.fmtAge(e.age))} · ${esc(e.dong || "동 정보 없음")}</span><span class="priority-reason">${HY.pill(p.label, p.tone)} ${esc(p.detail)}</span></span>
                  <span class="elder-row-cell"><em>수신</em>${livePill}</span>
                  <span class="elder-row-cell"><em>활동 추이</em>${trendPill(e.trend)}</span>
                  <span class="elder-row-cell"><em>돌봄 필요도</em>${disp.confirmed ? `<strong>${esc(disp.label)}</strong>` : disp.range ? `<strong class="tone-warn">${esc(disp.label)}</strong>` : `<span class="unmeasured">산출 전</span>`}</span>
                  <span class="elder-row-cell"><em>케이스</em>${c ? caseStatusPill(c.status) : `<span class="unmeasured">없음</span>`}</span>
                  ${icon("chevronRight", 18)}
                </button>`;
              }).join("")}</div>`}
            </section>
            <div class="two-col">
              <section class="panel">
                <div class="panel-head"><div><h3>진행 중 케이스</h3><p>실서버 GET /cases · ${activeCases.length}건</p></div></div>
                ${today.casesError ? `<div class="blocked-card"><strong>${icon("alert", 18)}케이스를 불러오지 못했어요</strong><p>${esc(today.casesError)}</p></div>` : activeCases.length ? `<div class="case-list-v3">${activeCases.map((c) => `<button type="button" class="case-row-v3" data-open-case="${c.id}"><div><strong>${esc(c.alias)}</strong><span class="muted-text">${esc(c.trigger || "확인 필요")} · ${esc(HY.fmtDateTime(c.opened_at))}</span></div><div class="case-row-pills">${caseStatusPill(c.status)}${c.score !== null && c.score !== undefined ? HY.pill(`${c.score}점 · ${levelLabel(c.level)}`, levelTone(c.level)) : ""}</div><p class="case-row-change">${esc((c.reasons && c.reasons[0] && (c.reasons[0].note || c.reasons[0].kind)) || "사유 정보 없음")}</p><span class="btn btn-primary btn-sm">케이스 열기 ${icon("arrowRight", 14)}</span></button>`).join("")}</div>` : `<div class="empty-state"><div class="empty-ico">${icon("folder", 24)}</div><div><p class="empty-title">진행 중인 케이스가 없어요</p><p class="empty-body">활동량 급감 등 변화가 감지되면 이곳에 표시돼요.</p></div></div>`}
              </section>
              <section class="panel">
                <div class="panel-head"><div><h3>지역별 위험도</h3><p>실서버 GET /map/risk · 점수가 산출되지 않은 대상자는 미채점으로 집계돼요.</p></div></div>
                ${today.riskError ? `<div class="blocked-card"><strong>${icon("alert", 18)}지역 위험도를 불러오지 못했어요</strong><p>${esc(today.riskError)}</p></div>` : riskItems.length ? `<div class="table-scroll"><table class="data-table"><thead><tr><th>동</th><th class="num">전체</th><th class="num">높음</th><th class="num">주의</th><th class="num">낮음</th><th class="num">미채점</th></tr></thead><tbody>${riskItems.map((r) => `<tr><td><strong>${esc(r.dong)}</strong></td><td class="num">${HY.fmtInt(r.total)}</td><td class="num">${HY.fmtInt(r.high)}</td><td class="num">${HY.fmtInt(r.watch)}</td><td class="num">${HY.fmtInt(r.low)}</td><td class="num">${HY.fmtInt(r.unscored)}</td></tr>`).join("")}</tbody></table></div>` : `<p class="muted-text">지역 위험도 데이터가 없어요.</p>`}
              </section>
            </div>
          </div>`;
        HY.qsa("[data-open-elder]", main).forEach((btn) => btn.addEventListener("click", () => HY.go(`#/worker/elder/${btn.dataset.openElder}`)));
        HY.qsa("[data-open-case]", main).forEach((btn) => btn.addEventListener("click", () => HY.go(`#/worker/case/${btn.dataset.openCase}`)));
        const retry = main.querySelector("[data-retry-today]");
        if (retry) retry.addEventListener("click", () => { today.elders = null; loadToday(false); });
        bindFallEvents();
      }

      /* ------------------------------------------------------ elder detail */
      async function loadElder(id, silent) {
        if (elderCache[id] && elderCache[id].loading) return;
        elderCache[id] = Object.assign({}, elderCache[id] || {}, { loading: true });
        const [dRes, sRes, mRes, lRes, cRes] = await Promise.allSettled([
          HY.api(`/elders/${encodeURIComponent(id)}`),
          HY.api(`/elders/${encodeURIComponent(id)}/score`),
          HY.api(`/elders/${encodeURIComponent(id)}/metrics/daily`),
          HY.api(`/elders/${encodeURIComponent(id)}/live`),
          HY.api("/cases"),
        ]);
        const entry = { loading: false, data: null, score: null, daily: null, live: null, cases: null, error: "", scoreError: "", dailyError: "", liveError: "", casesError: "" };
        if (dRes.status === "fulfilled") entry.data = dRes.value;
        else entry.error = HY.errorText(dRes.reason);
        if (sRes.status === "fulfilled") entry.score = sRes.value;
        else entry.scoreError = HY.errorText(sRes.reason);
        if (mRes.status === "fulfilled") entry.daily = mRes.value;
        else entry.dailyError = HY.errorText(mRes.reason);
        if (lRes.status === "fulfilled") entry.live = lRes.value;
        else entry.liveError = HY.errorText(lRes.reason);
        if (cRes.status === "fulfilled") entry.cases = (cRes.value && cRes.value.items) || [];
        else entry.casesError = HY.errorText(cRes.reason);
        elderCache[id] = entry;
        if (!destroyed) {
          const hash = JSON.stringify(entry);
          if (!silent || lastHash.elder !== hash) {
            lastHash.elder = hash;
            render();
          }
        }
      }

      function renderElder(id) {
        const entry = elderCache[id];
        if (!entry || entry.loading) {
          if (!entry) loadElder(id, false);
          main.innerHTML = `<div class="loading-block"><span class="spinner"></span>대상자 상세를 불러오는 중…</div>`;
          return;
        }
        const back = `<button type="button" class="back-link" data-back-today data-focus-key="back-today">${icon("arrowLeft", 16)}대상자 목록으로</button>`;
        if (entry.error) {
          main.innerHTML = `${back}<div class="blocked-card"><strong>${icon("alert", 20)}대상자 상세를 불러오지 못했어요</strong><p>${esc(entry.error)}</p><button type="button" class="btn btn-ghost" data-retry-elder="${id}">${icon("refresh", 16)}다시 불러오기</button></div>`;
          bindElderEvents(id);
          return;
        }
        const e = entry.data || {};
        const score = entry.score;
        const daily = entry.daily;
        const live = entry.live;
        const caseItem = (entry.cases || []).find((c) => c.elder_id === e.id) || null;
        const summary = activitySummary(daily);
        const dailyItems = (daily && daily.items) || [];
        const latest = dailyItems.filter((d) => d.valid !== false).slice(-1)[0] || null;
        const baselineMetrics = (daily && daily.baseline && daily.baseline.metrics) || {};
        const stabilityRows = [
          { key: "stance_diff_pct", label: "좌우 접지 시간 차이", unit: "%", value: latest ? latest.stance_diff_pct : null, base: baselineMetrics.stance_diff_pct },
          { key: "stride_cv_pct", label: "걸음 간격 변동", unit: "%", value: latest ? latest.stride_cv_pct : null, base: baselineMetrics.stride_cv_pct },
          { key: "heel_to_ball_ms", label: "뒤꿈치→발볼 시간", unit: "ms", value: latest ? latest.heel_to_ball_ms : null, base: baselineMetrics.heel_to_ball_ms },
        ];
        main.innerHTML = `
          <div class="elder-detail-v3">
            ${back}
            <section class="panel">
              <div class="detail-title-row">
                <span class="avatar avatar-elder lg">${esc((e.alias || "?").replace(/^어르신\s*/, "").slice(0, 1) || "?")}</span>
                <div><h2>${esc(e.alias)}</h2><p class="muted-text">${esc(HY.fmtAge(e.age))} · ${esc(e.dong || "동 정보 없음")} · 실서버 /elders/${esc(e.id)}</p></div>
                <div class="detail-title-pills">${collectionPill(e.collection && e.collection.status)}${trendPill(e.trend)}${e.open_case_id ? HY.pill(`케이스 #${esc(e.open_case_id)}`, "warn") : ""}</div>
              </div>
              <div class="detail-facts">
                <div><span>걷기 데이터 동의</span><strong>${e.consent ? (e.consent.gait ? "동의함" : "동의 안 함") : "—"}</strong></div>
                <div><span>보호자 알림 동의</span><strong>${e.consent ? (e.consent.guardian_alert ? "동의함" : "동의 안 함") : "—"}</strong></div>
                <div><span>보호자 관계</span><strong>${esc((e.guardian && e.guardian.relation) || "—")}</strong></div>
                <div><span>긴급 도움 요청</span><strong>${e.sos ? "접수됨" : "없음"}</strong></div>
              </div>
              <div class="detail-subsection">
                <h3 class="sub-title">기존 이용 서비스 (가상 이력)</h3>
                ${(e.virtual_history || []).length ? `<div class="chip-row">${e.virtual_history.map((h) => `<span class="pill pill-soft">${esc(h.name)} · ${esc(HY.VIRTUAL_HISTORY_LABELS[h.status] || h.status)}</span>`).join("")}</div>` : `<p class="muted-text">기존 이용 이력이 없어요.</p>`}
              </div>
            </section>

            <section class="panel">
              <div class="panel-head"><div><h3>돌봄 필요도</h3><p>실서버 GET /elders/${esc(e.id)}/score · 모든 정보가 확인되면 확정 점수, 일부 부족하면 가능 범위와 확인 항목을 표시해요.</p></div></div>
              ${entry.scoreError ? `<div class="blocked-card"><strong>${icon("alert", 18)}점수를 불러오지 못했어요</strong><p>${esc(entry.scoreError)}</p></div>` : scoreCardHTML(score)}
            </section>

            <section class="panel">
              <div class="panel-head"><div><h3>활동량 변화</h3><p>실서버 GET /elders/${esc(e.id)}/metrics/daily · ${daily ? sourceBadge(daily.source) : ""}</p></div></div>
              ${entry.dailyError ? `<div class="blocked-card"><strong>${icon("alert", 18)}활동 데이터를 불러오지 못했어요</strong><p>${esc(entry.dailyError)}</p></div>` : `
                <p class="evidence-sentence">${esc(summary.text)}</p>
                ${activityChart(daily)}
                <div class="detail-facts">
                  <div><span>평소 기준선</span><strong>${summary.baseline !== null ? `${HY.fmtInt(summary.baseline)}걸음` : "형성 중"}</strong></div>
                  <div><span>최근 평균</span><strong>${summary.recent !== null ? `${HY.fmtNum(summary.recent, 0)}걸음` : "미측정"}</strong></div>
                  <div><span>변화 시작일</span><strong>${esc(summary.changeDate || "—")}</strong></div>
                  <div><span>데이터 출처</span><strong>${daily ? sourceBadge(daily.source) : "—"}</strong></div>
                </div>
                ${daily && daily.data_reliability && (daily.data_reliability.notes || []).length ? `<p class="fine-print">${icon("info", 13)}${esc(daily.data_reliability.notes.join(" "))}</p>` : ""}`}
            </section>

            <section class="panel">
              <div class="panel-head"><div><h3>보행 안정성</h3><p>최근 유효일의 보행 안정성 지표와 평소 기준선을 비교해요. 기준선이 없으면 비교하지 않아요.</p></div></div>
              ${latest ? `<div class="detail-facts">${stabilityRows.map((r) => {
                const val = r.value !== null && r.value !== undefined ? `${HY.fmtNum(r.value, 1)}${r.unit}` : "미측정";
                const base = r.base !== null && r.base !== undefined ? `평소 ${HY.fmtNum(r.base, 1)}${r.unit}` : "평소 기준선 없음";
                return `<div><span>${esc(r.label)}</span><strong>${esc(val)}</strong><em class="fact-note">${esc(base)}</em></div>`;
              }).join("")}</div>` : `<p class="muted-text">최근 유효한 보행 안정성 기록이 없어요.</p>`}
              <p class="fine-print">${icon("info", 13)}보폭(걸음 길이)은 아직 수집·검증되지 않아 확인 필요 항목으로 남아 있어요. 실측 보행 안정성은 현장 검증 전 참고 지표예요.</p>
            </section>

            <section class="panel">
              <div class="panel-head"><div><h3>실시간 센서</h3><p>실서버 GET /elders/${esc(e.id)}/live · 수신 여부는 received_at 기준이에요.</p></div></div>
              ${liveSectionHTML(live, entry.liveError, e)}
            </section>

            <section class="panel">
              <div class="panel-head"><div><h3>AI 추천·서비스 연계</h3><p>케이스가 있으면 같은 검토 화면으로 바로 이동할 수 있어요.</p></div>${caseItem ? caseStatusPill(caseItem.status) : ""}</div>
              ${entry.casesError ? `<div class="blocked-card"><strong>${icon("alert", 18)}케이스 정보를 불러오지 못했어요</strong><p>${esc(entry.casesError)}</p></div>` : caseItem ? `
                <div class="callout callout-info">${icon("spark", 16)}<div><strong>${esc(caseItem.alias)} · ${esc(caseItem.trigger || "확인 필요")} · ${caseItem.score !== null && caseItem.score !== undefined ? `${caseItem.score}점 (${levelLabel(caseItem.level)})` : "점수 산정 전"}</strong><p>${esc((caseItem.reasons && caseItem.reasons[0] && (caseItem.reasons[0].note || caseItem.reasons[0].kind)) || "사유 정보 없음")}</p></div></div>
                <div class="future-slot-action"><span>${caseStatusPill(caseItem.status)} ${caseItem.pending_checkins ? HY.pill(`대기 안부 확인 ${caseItem.pending_checkins}건`, "warn") : ""}</span><div class="action-buttons"><button type="button" class="btn btn-ghost" data-open-case="${caseItem.id}">케이스 상세</button><button type="button" class="btn btn-primary" data-open-review="${caseItem.id}">AI 추천 검토 열기 ${icon("arrowRight", 16)}</button></div></div>` : `<div class="callout callout-soft">${icon("info", 16)}<div><strong>진행 중인 케이스가 없어요</strong><p>활동량 급감 등 변화가 감지되면 케이스와 AI 추천이 만들어져 이곳에서 연결돼요.</p></div></div>`}
            </section>

            <section class="panel">
              <div class="panel-head"><div><h3>상담 및 서비스 연계</h3><p>상담 저장·조회 API는 신규 백엔드에서 준비 중이에요. 서비스 연계는 AI 추천 검토와 신청 도움 요청으로 연결돼요.</p></div></div>
              <div class="callout callout-soft">${icon("info", 16)}<div><strong>상담 기록</strong><p>케이스 상세의 상담 목록은 아직 서버 API가 없어 “준비 중”으로 표시돼요. 상담 저장 기능이 준비되면 이 영역에 연결돼요.</p></div></div>
            </section>
          </div>`;
        bindElderEvents(id);
      }

      function bindElderEvents(id) {
        const back = main.querySelector("[data-back-today]");
        if (back) back.addEventListener("click", () => HY.go("#/worker"));
        HY.qsa("[data-open-case]", main).forEach((btn) => btn.addEventListener("click", () => HY.go(`#/worker/case/${btn.dataset.openCase}`)));
        HY.qsa("[data-open-review]", main).forEach((btn) => btn.addEventListener("click", () => HY.go(`#/worker/review/${btn.dataset.openReview}`)));
        const retry = main.querySelector(`[data-retry-elder="${id}"]`);
        if (retry) retry.addEventListener("click", () => { delete elderCache[id]; render(); });
      }

      /* ------------------------------------------------------ case detail */
      async function loadCase(id, silent) {
        if (caseCache[id] && caseCache[id].loading) return;
        caseCache[id] = Object.assign({}, caseCache[id] || {}, { loading: true });
        const [cRes, rRes] = await Promise.allSettled([HY.api(`/cases/${encodeURIComponent(id)}`), HY.api(`/cases/${encodeURIComponent(id)}/recommendations`)]);
        const entry = { loading: false, data: null, recs: null, error: "", recsError: "" };
        if (cRes.status === "fulfilled") entry.data = cRes.value;
        else entry.error = HY.errorText(cRes.reason);
        if (rRes.status === "fulfilled") entry.recs = rRes.value;
        else entry.recsError = HY.errorText(rRes.reason);
        if (entry.data && entry.data.elder_id) {
          const [eRes, dRes, sRes] = await Promise.allSettled([
            HY.api(`/elders/${entry.data.elder_id}`),
            HY.api(`/elders/${entry.data.elder_id}/metrics/daily`),
            HY.api(`/elders/${entry.data.elder_id}/score`),
          ]);
          entry.elder = eRes.status === "fulfilled" ? eRes.value : null;
          entry.daily = dRes.status === "fulfilled" ? dRes.value : null;
          entry.score = sRes.status === "fulfilled" ? sRes.value : null;
        }
        caseCache[id] = entry;
        if (!destroyed) {
          const hash = JSON.stringify(entry);
          if (!silent || lastHash.case !== hash) {
            lastHash.case = hash;
            render();
          }
        }
      }

      function renderCase(id) {
        const entry = caseCache[id];
        if (!entry || entry.loading) {
          if (!entry) loadCase(id, false);
          main.innerHTML = `<div class="loading-block"><span class="spinner"></span>케이스 상세를 불러오는 중…</div>`;
          return;
        }
        const back = `<button type="button" class="back-link" data-back-cases data-focus-key="back-cases">${icon("arrowLeft", 16)}케이스 목록으로</button>`;
        if (entry.error) {
          main.innerHTML = `${back}<div class="blocked-card"><strong>${icon("alert", 20)}케이스를 불러오지 못했어요</strong><p>${esc(entry.error)}</p><button type="button" class="btn btn-ghost" data-retry-case="${id}">${icon("refresh", 16)}다시 불러오기</button></div>`;
          bindCaseEvents(id);
          return;
        }
        const c = entry.data || {};
        const recs = (entry.recs && entry.recs.items) || [];
        const services = recs.filter((i) => i.kind === "service");
        const places = recs.filter((i) => i.kind === "place");
        const approved = services.filter((i) => i.review_status === "approved");
        const pending = services.filter((i) => !i.review_status || i.review_status === "pending");
        const requests = recs.filter((i) => i.request);
        const summary = activitySummary(entry.daily);
        const signals = (services[0] && services[0].activity_changes) || {};
        main.innerHTML = `
          <div class="elder-detail-v3">
            ${back}
            <section class="panel">
              <div class="detail-title-row">
                <span class="avatar avatar-elder lg">${esc((c.alias || "?").replace(/^어르신\s*/, "").slice(0, 1) || "?")}</span>
                <div><h2>${esc(c.alias)} · 케이스 #${esc(c.id)}</h2><p class="muted-text">${esc(HY.fmtAge(c.age))} · ${esc(c.dong || "")} · ${esc(c.trigger || "확인 필요")} · ${esc(HY.fmtDateTime(c.opened_at))}</p></div>
                <div class="detail-title-pills">${caseStatusPill(c.status)}${c.score !== null && c.score !== undefined ? HY.pill(`${c.score}점 · ${levelLabel(c.level)}`, levelTone(c.level)) : ""}</div>
              </div>
              <div class="detail-facts">
                <div><span>케이스 상태</span><strong>${esc((HY.CASE_STATUS_LABELS[c.status] || {}).label || c.status || "—")}</strong></div>
                <div><span>대기 안부 확인</span><strong>${HY.fmtInt(c.pending_checkins || 0)}건</strong></div>
                <div><span>보호자 확인 생략</span><strong>${c.skipped_guardian ? "예" : "아니오"}</strong></div>
                <div><span>담당자</span><strong>${esc(account.display_name || "담당 복지사")}</strong></div>
              </div>
              <div class="detail-subsection"><h3 class="sub-title">케이스 사유</h3><ul class="bullet-list">${(c.reasons || []).map((r) => `<li>${esc(r.note || r.kind || "사유")}</li>`).join("") || "<li>사유 정보 없음</li>"}</ul></div>
              <div class="future-slot-action"><span>${approved.length ? HY.pill(`승인 서비스 ${approved.length}개`, "ok") : HY.pill("승인 서비스 없음", "muted")} ${pending.length ? HY.pill(`검토 대기 ${pending.length}개`, "info") : ""} ${requests.length ? HY.pill(`신청 도움 요청 ${requests.length}건`, "warn") : ""}</span><div class="action-buttons"><button type="button" class="btn btn-ghost" data-open-elder="${c.elder_id}">대상자 상세</button><button type="button" class="btn btn-primary" data-open-review="${c.id}">AI 추천 검토 열기 ${icon("arrowRight", 16)}</button></div></div>
            </section>
            <section class="panel">
              <div class="panel-head"><div><h3>활동량 변화</h3><p>${entry.daily ? sourceBadge(entry.daily.source) : ""}</p></div></div>
              <p class="evidence-sentence">${esc(summary.text)}</p>
              ${activityChart(entry.daily)}
              ${signalsHTML(signals)}
            </section>
            <section class="panel">
              <div class="panel-head"><div><h3>돌봄 필요도</h3><p>실서버 GET /elders/${esc(c.elder_id)}/score</p></div></div>
              ${scoreCardHTML(entry.score)}
            </section>
            <section class="panel">
              <div class="panel-head"><div><h3>추천 서비스·신청 연계</h3><p>추천 서비스 ${services.length}개 · 주변 시설 ${places.length}개</p></div></div>
              ${entry.recsError ? `<div class="blocked-card"><strong>${icon("alert", 18)}추천을 불러오지 못했어요</strong><p>${esc(entry.recsError)}</p></div>` : services.length ? `<div class="case-service-list">${services.map((i) => `<div class="case-service-row"><div><strong>${esc(i.name)}</strong><span>${esc(i.reason || i.group_reason || "")}</span></div><div class="case-row-pills">${groupPill(i)}${reviewStatusPill(i)}${i.request ? requestPill(i.request) : ""}</div></div>`).join("")}</div>` : `<p class="muted-text">추천 서비스가 없어요.</p>`}
            </section>
            <section class="panel">
              <div class="panel-head"><div><h3>상담 기록</h3><p>상담 저장·조회 API는 준비 중이에요.</p></div></div>
              <div class="callout callout-soft">${icon("info", 16)}<div><strong>상담 기록 준비 중</strong><p>현재 케이스 응답의 상담 목록은 비어 있어요. 상담 저장 기능이 준비되면 이 영역에 표시돼요.</p></div></div>
            </section>
          </div>`;
        bindCaseEvents(id);
      }

      function bindCaseEvents(id) {
        const back = main.querySelector("[data-back-cases]");
        if (back) back.addEventListener("click", () => HY.go("#/worker/cases"));
        HY.qsa("[data-open-review]", main).forEach((btn) => btn.addEventListener("click", () => HY.go(`#/worker/review/${btn.dataset.openReview}`)));
        HY.qsa("[data-open-elder]", main).forEach((btn) => btn.addEventListener("click", () => HY.go(`#/worker/elder/${btn.dataset.openElder}`)));
        const retry = main.querySelector(`[data-retry-case="${id}"]`);
        if (retry) retry.addEventListener("click", () => { delete caseCache[id]; render(); });
      }

      /* ------------------------------------------------------ review */
      function getDraft(caseId, item) {
        if (!drafts[caseId]) drafts[caseId] = {};
        let d = drafts[caseId][item.id];
        const serverReview = item.review || null;
        const baseReviewId = serverReview ? serverReview.id : null;
        if (!d) {
          d = {
            decision: serverReview ? serverReview.action : null,
            reasonCode: serverReview ? (serverReview.action === "approved" ? "suitable" : "") : "",
            reasonText: serverReview && serverReview.reason ? serverReview.reason : "",
            guardianMessage: serverReview && serverReview.guardian_message ? serverReview.guardian_message : "",
            baseReviewId,
          };
          drafts[caseId][item.id] = d;
        } else if ((d.baseReviewId || null) !== baseReviewId) {
          // 다른 담당자가 먼저 처리했거나 서버 상태가 바뀌면 로컬 초안을 서버 값으로 맞춘다.
          d.decision = serverReview ? serverReview.action : null;
          d.reasonCode = serverReview ? (serverReview.action === "approved" ? "suitable" : "") : "";
          d.reasonText = serverReview && serverReview.reason ? serverReview.reason : "";
          d.guardianMessage = serverReview && serverReview.guardian_message ? serverReview.guardian_message : "";
          d.baseReviewId = baseReviewId;
        }
        return d;
      }

      function validateServiceDrafts(caseId, services) {
        const list = services || [];
        const ds = list.map((item) => ({ item, d: getDraft(caseId, item) }));
        const approved = ds.filter((x) => x.d.decision === "approved");
        const missingDecision = ds.find((x) => !x.d.decision);
        const blocked = approved.find((x) => !canApproveItem(x.item).ok);
        const missingReason = ds.find((x) => {
          if (!x.d.decision) return false;
          if (!x.d.reasonCode && !(x.d.reasonText || "").trim()) return true;
          return x.d.reasonCode === "other" && !(x.d.reasonText || "").trim();
        });
        const missingMessage = approved.find((x) => !(x.d.guardianMessage || "").trim());
        let approveReason = "";
        if (!list.length) approveReason = "검토할 추천 서비스가 없어요.";
        else if (missingDecision) approveReason = "모든 추천 서비스의 처리 방법(승인·보류·반려)을 선택해 주세요.";
        else if (blocked) approveReason = `${blocked.item.name}: ${canApproveItem(blocked.item).reason}`;
        else if (missingReason) approveReason = `${missingReason.item.name}: 판단 사유를 선택하거나 입력해 주세요.`;
        else if (missingMessage) approveReason = `${missingMessage.item.name}: 보호자에게 전달할 안내 문구를 입력해 주세요.`;
        else if (approved.length === 0) approveReason = "승인할 서비스를 하나 이상 선택해 주세요.";
        let saveReason = "";
        if (!list.length) saveReason = "검토할 추천 서비스가 없어요.";
        else if (missingDecision) saveReason = "모든 추천 서비스의 처리 방법(승인·보류·반려)을 선택해 주세요.";
        else if (missingReason) saveReason = `${missingReason.item.name}: 판단 사유를 선택하거나 입력해 주세요.`;
        else if (approved.length > 0) saveReason = "승인할 서비스가 있으면 ‘승인·전달’을 눌러 주세요.";
        return { approved, approveCount: approved.length, approveDisabled: !!approveReason || approved.length === 0, approveReason, saveDisabled: !!saveReason, saveReason };
      }

      function serviceCardHTML(caseId, item, editable) {
        const d = getDraft(caseId, item);
        const can = canApproveItem(item);
        const quotes = quoteList(item);
        const eligibility = item.eligibility || null;
        const eligibilityText = eligibility && eligibility.text ? HY.decodeEntities(eligibility.text) : "";
        const groupReason = item.group_reason || "";
        const decisionBtns = ["approved", "held", "rejected"]
          .map((key) => {
            const active = d.decision === key;
            const disabled = !editable || (key === "approved" && !can.ok);
            return `<button type="button" class="decision-btn ${key} ${active ? "active" : ""}" data-decision="${key}" data-item-id="${esc(item.id)}" data-focus-key="dec-${esc(item.id)}-${key}" role="radio" aria-checked="${active}" ${disabled ? "disabled" : ""}>${key === "approved" ? icon("check", 14) : key === "held" ? icon("clock", 14) : icon("x", 14)}${esc(HY.REVIEW_ACTION_LABELS[key])}</button>`;
          })
          .join("");
        const showReason = !!d.decision;
        return `
          <article class="candidate-card real-candidate ${item.group === "excluded" ? "is-blocked" : ""}" data-item-id="${esc(item.id)}">
            <div class="candidate-head">
              <div><h4>${esc(item.name)}</h4><p class="candidate-oneliner">${esc(item.summary || "")}</p></div>
              <div class="candidate-pills">${groupPill(item)}${reviewStatusPill(item)}${confidencePill(item)}${HY.pill(publicSourceLabel(item.source), "soft")}</div>
            </div>
            ${groupReason ? `<div class="inline-${item.group === "excluded" ? "warn" : "info"}" role="note">${icon("info", 16)}<span><strong>${item.group === "excluded" ? "추천 제외 사유" : "검토 안내"}:</strong> ${esc(groupReason)}</span></div>` : ""}
            <div class="ai-reason-box">
              <span class="evidence-label">${icon("spark", 14)}AI 작성 설명 · 추천 이유</span>
              <p>${esc(item.reason || "AI 추천 이유가 제공되지 않았어요.")}</p>
              ${item.necessity && item.necessity.direction ? `<p class="ai-sub">지원 방향: ${esc(item.necessity.direction)} · ${esc(item.necessity.label || "")}</p>` : ""}
            </div>
            <div class="public-summary-box">
              <span class="evidence-label">${icon("file", 14)}공공데이터 요약</span>
              <p>${esc(item.summary || "공공데이터 요약이 제공되지 않았어요.")}</p>
            </div>
            <div class="evidence-block">
              <div class="evidence-block-head">
                <strong>${icon("file", 15)}공공데이터 원문 근거</strong>
                <span class="evidence-meta">${esc(publicSourceLabel(item.source))} · 서비스 ID <code>${esc(item.service_id || "—")}</code> · 조회 시각 ${esc(item.cited_from && item.cited_from.fetched_at ? HY.fmtDateTime(item.cited_from.fetched_at) : "—")}</span>
              </div>
              ${quotes.length
                ? quotes.map((q, idx) => `<blockquote class="evidence-quote"><span class="quote-tag">원문 인용 ${idx + 1}${q.section ? ` · ${esc(SECTION_LABELS[q.section] || q.section)}` : ""}</span><p>${esc(q.text)}</p><span class="quote-meta">${esc(publicSourceLabel(q.source))} · 조회 ${esc(q.fetched_at ? HY.fmtDateTime(q.fetched_at) : "—")}</span></blockquote>`).join("")
                : `<div class="inline-warn" role="note">${icon("alert", 16)}<span>공공데이터 원문 인용이 없어 이 서비스는 승인할 수 없어요. 보류 또는 반려로 처리해 주세요.</span></div>`}
            </div>
            <dl class="candidate-facts">
              <div><dt>이용 조건</dt><dd>${eligibilityText ? esc(eligibilityText) : "이용 조건 정보가 확인되지 않았어요 — 확인 필요"}${eligibility && eligibility.status === "needs_check" ? ` ${HY.pill("이용 조건 확인 필요", "warn")}` : ""}</dd></div>
              <div><dt>기존 이용 여부</dt><dd>${item.usage === "using" ? "이용 중" : item.usage === "none" ? "이용 안 함" : "기존 이용 여부 확인 필요"}</dd></div>
              <div><dt>신청 방법</dt><dd>${esc(item.apply || "신청 방법 정보 없음 — 확인 필요")}</dd></div>
              <div><dt>문의처</dt><dd>${esc(item.contact || "문의처 정보 없음")}</dd></div>
              <div><dt>공식 신청 링크</dt><dd>${item.link ? `<a href="${HY.attr(item.link)}" target="_blank" rel="noopener noreferrer">${esc(item.link)}</a>` : "공식 온라인 신청 주소 없음 — 방문·상담 또는 도움 요청"}</dd></div>
              <div><dt>조회 시각</dt><dd>${esc(item.cited_from && item.cited_from.fetched_at ? HY.fmtDateTime(item.cited_from.fetched_at) : "—")} · ${esc((item.cited_from && item.cited_from.tool) || "출처 도구 미상")}</dd></div>
            </dl>
            ${item.review ? `<div class="review-latest"><strong>최근 처리: ${esc(HY.REVIEW_ACTION_LABELS[item.review.action] || item.review.action)}</strong><span>${esc(HY.fmtDateTime(item.review.reviewed_at))}</span><p>사유: ${esc(item.review.reason || "—")}</p>${item.review.guardian_message ? `<p>보호자 안내: ${esc(item.review.guardian_message)}</p>` : ""}</div>` : ""}
            ${item.request ? `<div class="request-inline"><strong>${icon("handHeart", 15)}보호자 신청 도움 요청</strong>${requestPill(item.request)}<span>${esc(HY.fmtDateTime(item.request.help_requested_at))}</span>${item.request.note ? `<p>처리 메모: ${esc(item.request.note)}</p>` : ""}${requestActionsHTML(item.request)}</div>` : ""}
            <div class="candidate-decision">
              <div class="decision-group" role="radiogroup" aria-label="${esc(item.name)} 처리 방법">${decisionBtns}</div>
              ${!can.ok ? `<p class="action-reason">${icon("info", 14)}<span>${esc(can.reason)}</span></p>` : ""}
              ${showReason ? `<div class="reason-fields">
                <label class="field"><span>판단 사유 <em>*</em></span>
                  <select class="input" data-reason-code data-item-id="${esc(item.id)}" data-focus-key="reason-code-${esc(item.id)}" ${editable ? "" : "disabled"}>
                    <option value="">사유를 선택해 주세요</option>
                    ${REASON_OPTIONS.map((o) => `<option value="${esc(o.code)}" ${d.reasonCode === o.code ? "selected" : ""}>${esc(o.label)}</option>`).join("")}
                  </select>
                </label>
                <label class="field"><span>직접 입력 ${d.reasonCode === "other" ? "(기타 선택 시 필수)" : "(선택)"}</span>
                  <input class="input" type="text" maxlength="300" data-reason-text data-item-id="${esc(item.id)}" data-focus-key="reason-text-${esc(item.id)}" value="${HY.attr(d.reasonText || "")}" placeholder="사유를 직접 적어 주세요" ${editable ? "" : "disabled"} />
                </label>
              </div>
              <label class="field"><span>보호자에게 전달할 안내 ${d.decision === "approved" ? "<em>*</em>" : "(승인 시 필수)"}</span>
                <textarea class="input textarea" rows="2" maxlength="500" data-guardian-message data-item-id="${esc(item.id)}" data-focus-key="guardian-msg-${esc(item.id)}" placeholder="보호자가 서비스 상세에서 보게 되는 안내 문구예요" ${editable ? "" : "disabled"}>${esc(d.guardianMessage || "")}</textarea>
              </label>` : `<p class="fine-print">${icon("info", 13)}승인·보류·반려 중 하나를 선택하면 판단 사유와 보호자 안내 입력란이 나타나요.</p>`}
            </div>
          </article>`;
      }

      function requestActionsHTML(request) {
        const next = NEXT_REQUEST_STATUS[request.status];
        if (!next) return `<span class="pill pill-ok">${icon("checkCircle", 13)}이용 시작까지 완료됐어요</span>`;
        return `<div class="request-advance"><label class="sr-only" for="req-note-${esc(request.id)}">처리 메모</label><input class="input" id="req-note-${esc(request.id)}" type="text" maxlength="300" placeholder="처리 메모 (선택)" data-request-note="${esc(request.id)}" data-focus-key="req-note-${esc(request.id)}" /><button type="button" class="btn btn-primary btn-sm" data-advance-request="${esc(request.id)}" data-next-status="${esc(next)}" data-focus-key="req-advance-${esc(request.id)}">${icon("arrowRight", 14)}${esc(REQUEST_NEXT_LABEL[request.status] || "다음 단계로")}</button></div>`;
      }

      function placeCardHTML(item) {
        const extra = item.extra || {};
        return `<article class="candidate-card place-card" data-item-id="${esc(item.id)}">
          <div class="candidate-head"><div><h4>${esc(item.name)}</h4><p class="candidate-oneliner">${esc(item.facility_group || "복지시설")}${item.subtype ? ` · ${esc(item.subtype)}` : ""}${item.distance_m !== null && item.distance_m !== undefined ? ` · ${HY.fmtInt(item.distance_m)}m` : ""}</p></div><div class="candidate-pills">${groupPill(item)}${reviewStatusPill(item)}${confidencePill(item)}</div></div>
          <dl class="candidate-facts">
            <div><dt>시설 구분</dt><dd>${esc(item.facility_group || "—")}</dd></div>
            <div><dt>주소</dt><dd>${esc(extra.address || "주소 정보 없음")}</dd></div>
            <div><dt>전화</dt><dd>${esc(extra.phone || extra.contact || "전화 정보 없음")}</dd></div>
            <div><dt>출처·조회 시각</dt><dd>${esc(publicSourceLabel(item.source))} · ${esc(item.cited_from && item.cited_from.fetched_at ? HY.fmtDateTime(item.cited_from.fetched_at) : "—")}</dd></div>
          </dl>
          <p class="fine-print">${icon("info", 13)}주변 복지시설 후보는 참고 정보예요. 이 화면의 승인·전달 대상은 추천 서비스이며, 시설 후보는 별도 검토가 필요해요.</p>
        </article>`;
      }

      async function loadReviewCases(selectCaseId, silent) {
        if (review.loading) return;
        review.loading = true;
        review.casesError = "";
        try {
          const res = await HY.api("/cases");
          review.cases = (res && res.items) || [];
        } catch (err) {
          review.casesError = HY.errorText(err);
          review.cases = [];
        }
        const summaries = {};
        await Promise.all(
          (review.cases || []).map(async (c) => {
            try {
              const r = await HY.api(`/cases/${c.id}/recommendations`);
              const items = (r && r.items) || [];
              const services = items.filter((i) => i.kind === "service");
              summaries[c.id] = {
                total: services.length,
                pending: services.filter((i) => !i.review_status || i.review_status === "pending").length,
                approved: services.filter((i) => i.review_status === "approved").length,
                held: services.filter((i) => i.review_status === "held").length,
                rejected: services.filter((i) => i.review_status === "rejected").length,
                requests: items.filter((i) => i.request).length,
              };
            } catch (e) {
              summaries[c.id] = { total: 0, pending: 0, approved: 0, held: 0, rejected: 0, requests: 0 };
            }
          })
        );
        review.summaries = summaries;
        const routeCaseId = selectCaseId || currentRoute.params.caseId || null;
        const chosen = routeCaseId || (review.cases[0] && review.cases[0].id) || null;
        review.selectedCaseId = chosen;
        review.loading = false;
        if (chosen) await loadReviewCase(chosen, silent);
        else if (!destroyed) render();
      }

      async function loadReviewCase(caseId, silent) {
        review.selectedCaseId = caseId;
        review.error = "";
        const [cRes, rRes] = await Promise.allSettled([HY.api(`/cases/${encodeURIComponent(caseId)}`), HY.api(`/cases/${encodeURIComponent(caseId)}/recommendations`)]);
        if (cRes.status === "fulfilled") review.caseData = cRes.value;
        else {
          review.error = HY.errorText(cRes.reason);
          review.caseData = null;
        }
        if (rRes.status === "fulfilled") review.recs = rRes.value;
        else {
          review.error = review.error || HY.errorText(rRes.reason);
          review.recs = null;
        }
        if (review.caseData && review.caseData.elder_id) {
          const eid = review.caseData.elder_id;
          const [eRes, dRes, sRes] = await Promise.allSettled([HY.api(`/elders/${eid}`), HY.api(`/elders/${eid}/metrics/daily`), HY.api(`/elders/${eid}/score`)]);
          review.elder = eRes.status === "fulfilled" ? eRes.value : null;
          review.daily = dRes.status === "fulfilled" ? dRes.value : null;
          review.score = sRes.status === "fulfilled" ? sRes.value : null;
        }
        if (!destroyed) {
          const hash = JSON.stringify({ c: review.caseData, r: review.recs, e: review.elder, d: review.daily, s: review.score });
          if (!silent || lastHash.review !== hash) {
            lastHash.review = hash;
            render();
          }
        }
      }

      function reviewCounts(recs) {
        const services = ((recs && recs.items) || []).filter((i) => i.kind === "service");
        return {
          total: services.length,
          pending: services.filter((i) => !i.review_status || i.review_status === "pending").length,
          approved: services.filter((i) => i.review_status === "approved").length,
          held: services.filter((i) => i.review_status === "held").length,
          rejected: services.filter((i) => i.review_status === "rejected").length,
          requests: ((recs && recs.items) || []).filter((i) => i.request).length,
        };
      }

      function stageStepsHTML(c, recs) {
        const counts = reviewCounts(recs);
        const anyApproved = counts.approved > 0;
        const allReviewed = counts.total > 0 && counts.pending === 0;
        const anyRequest = counts.requests > 0;
        const items = (recs && recs.items) || [];
        const started = items.some((i) => i.request && ["institution_confirmed", "service_started"].includes(i.request.status));
        const steps = [
          { label: "AI 판단 완료", state: "done", note: c.trigger ? `${c.trigger}` : "판단 결과 있음" },
          { label: "담당자 검토", state: allReviewed ? "done" : "current", note: allReviewed ? "검토 완료" : `대기 ${counts.pending}개` },
          { label: "보호자 전달", state: anyApproved ? "done" : allReviewed ? "pending" : "pending", note: anyApproved ? `승인 ${counts.approved}개` : "승인 후 전달" },
          { label: "신청 진행", state: started ? "done" : anyRequest ? "current" : "pending", note: started ? "기관 접수·이용 단계" : anyRequest ? "도움 요청 접수" : "신청 전" },
        ];
        return `<ol class="stage-steps">${steps.map((s) => `<li class="stage-step ${s.state}"><span class="stage-dot">${s.state === "done" ? icon("check", 13) : s.state === "current" ? "●" : "○"}</span><strong>${esc(s.label)}</strong><em>${esc(s.note)}</em></li>`).join("")}</ol>`;
      }

      function reviewListHTML() {
        const cases = review.cases || [];
        if (review.casesError) return `<div class="blocked-card"><strong>${icon("alert", 18)}케이스 목록을 불러오지 못했어요</strong><p>${esc(review.casesError)}</p></div>`;
        if (!cases.length) return `<div class="empty-state"><div class="empty-ico">${icon("folder", 24)}</div><div><p class="empty-title">검토할 케이스가 없어요</p><p class="empty-body">활동량 급감 등 변화가 감지되면 케이스와 AI 추천이 만들어져요.</p></div></div>`;
        return `<div class="review-list">${cases
          .map((c) => {
            const s = review.summaries[c.id] || { total: 0, pending: 0, approved: 0, requests: 0 };
            const active = review.selectedCaseId === c.id;
            return `<button type="button" class="review-item ${active ? "active" : ""}" data-open-review="${c.id}" data-focus-key="case-${c.id}">
              <span class="review-item-top"><strong>${esc(c.alias)}</strong><span class="review-item-ver">케이스 #${esc(c.id)}</span>${caseStatusPill(c.status)}</span>
              <span class="review-item-pills">${c.score !== null && c.score !== undefined ? HY.pill(`${c.score}점 · ${levelLabel(c.level)}`, levelTone(c.level)) : HY.pill("점수 산정 전", "muted")}${s.pending ? HY.pill(`검토 대기 ${s.pending}개`, "info") : ""}${s.approved ? HY.pill(`승인 ${s.approved}개`, "ok") : ""}${s.requests ? HY.pill(`도움 요청 ${s.requests}건`, "warn") : ""}</span>
              <span class="review-item-change">${esc((c.reasons && c.reasons[0] && (c.reasons[0].note || c.reasons[0].kind)) || "사유 정보 없음")}</span>
              <span class="review-item-meta"><span>추천 서비스 ${s.total}개</span><span>${esc(HY.fmtShortDateTime(c.opened_at))}</span></span>
            </button>`;
          })
          .join("")}</div>`;
      }

      function renderReview() {
        if (!review.cases && !review.casesError && !review.loading) {
          loadReviewCases(currentRoute.params.caseId || null, false);
          main.innerHTML = `<div class="loading-block"><span class="spinner"></span>AI 추천 검토 건을 불러오는 중…</div>`;
          return;
        }
        const recs = review.recs;
        const c = review.caseData;
        const counts = reviewCounts(recs);
        const services = ((recs && recs.items) || []).filter((i) => i.kind === "service");
        const places = ((recs && recs.items) || []).filter((i) => i.kind === "place");
        const filtered = services.filter((i) => {
          if (reviewFilter === "all") return true;
          if (reviewFilter === "pending") return !i.review_status || i.review_status === "pending";
          return i.review_status === reviewFilter;
        });
        const summary = activitySummary(review.daily);
        const firstService = services[0] || null;
        const activityChanges = (firstService && firstService.activity_changes) || {};
        const necessity = (firstService && firstService.necessity) || {};
        const selectedCaseId = review.selectedCaseId;
        const hasDetail = !!currentRoute.params.caseId;
        const validation = validateServiceDrafts(selectedCaseId, services);
        const editable = !reviewBusy;
        const detailHTML = c
          ? `<div class="review-detail" data-case-id="${esc(c.id)}">
              <button type="button" class="back-link mobile-only" data-back-review-list data-focus-key="back-review-list">${icon("arrowLeft", 16)}검토 목록으로</button>
              <div class="review-detail-head">
                <div>
                  <div class="review-detail-title"><h2>${esc(c.alias)}</h2><span class="muted-text">${esc(HY.fmtAge(c.age))} · ${esc(c.dong || "")} · 케이스 #${esc(c.id)}</span></div>
                  <div class="review-detail-pills">${caseStatusPill(c.status)}${c.score !== null && c.score !== undefined ? HY.pill(`${c.score}점 · ${levelLabel(c.level)}`, levelTone(c.level)) : HY.pill("점수 산정 전", "muted")}${HY.pill(c.trigger || "확인 필요", "soft")}</div>
                  <p class="muted-text">케이스 열림 ${esc(HY.fmtDateTime(c.opened_at))} · 추천 생성 ${esc(recs && recs.items && recs.items[0] ? HY.fmtDateTime(recs.items[0].generated_at) : "—")}</p>
                </div>
              </div>
              ${reviewNotice ? `<div class="inline-info" role="status">${icon("info", 18)}<span>${esc(reviewNotice)}</span></div>` : ""}
              ${reviewError ? `<div class="inline-error" role="alert">${icon("alert", 18)}<span>${esc(reviewError)}</span></div>` : ""}
              ${stageStepsHTML(c, recs)}
              <section class="detail-section">
                <h3>1. 판단 요약</h3>
                <p class="v3-body-text">${esc(activityChanges.label || "활동 변화 설명이 제공되지 않았어요.")}${necessity.direction ? ` · ${esc(necessity.direction)}` : ""}</p>
                <div class="detail-facts">
                  <div><span>활동 변화</span><strong>${esc(summary.text)}</strong></div>
                  <div><span>추천 필요성</span><strong>${esc(necessity.label || activityChanges.label || "—")}</strong></div>
                  <div><span>데이터 신뢰도</span><strong>${firstService ? confidencePill(firstService) : "—"}</strong></div>
                  <div><span>수집 출처</span><strong>${firstService && firstService.data_confidence ? sourceBadge(firstService.data_confidence.source) : "—"}</strong></div>
                </div>
                <div class="detail-facts">
                  ${Object.entries(necessity.facts || {}).map(([k, v]) => `<div><span>${esc(k === "ltc_grade" ? "장기요양등급" : k === "low_income" ? "저소득" : k === "lives_alone" ? "독거" : k)}</span><strong>${esc(v === "yes" ? "해당" : v === "no" ? "해당 없음" : String(v))}</strong></div>`).join("")}
                </div>
                ${(c.reasons || []).length ? `<ul class="reason-list">${c.reasons.map((r) => `<li>${icon("info", 14)}<span>${esc(r.note || r.kind || "사유")}</span></li>`).join("")}</ul>` : ""}
              </section>
              <section class="detail-section">
                <h3>2. 활동 변화</h3>
                <p class="evidence-sentence">${esc(summary.text)}</p>
                ${activityChart(review.daily)}
                ${signalsHTML(activityChanges)}
                <div class="detail-facts">
                  <div><span>평소 기준선</span><strong>${summary.baseline !== null ? `${HY.fmtInt(summary.baseline)}걸음` : "형성 중"}</strong></div>
                  <div><span>최근 평균</span><strong>${summary.recent !== null ? `${HY.fmtNum(summary.recent, 0)}걸음` : "미측정"}</strong></div>
                  <div><span>변화 시작일</span><strong>${esc(summary.changeDate || "—")}</strong></div>
                  <div><span>데이터 출처</span><strong>${review.daily ? sourceBadge(review.daily.source) : "—"}</strong></div>
                </div>
                ${review.daily && review.daily.data_reliability && (review.daily.data_reliability.notes || []).length ? `<p class="fine-print">${icon("info", 13)}${esc(review.daily.data_reliability.notes.join(" "))}</p>` : ""}
              </section>
              <section class="detail-section">
                <h3>3. 추천 서비스 <span class="sub-count">${services.length}개</span></h3>
                <div class="filter-chips review-filters" role="tablist" aria-label="검토 상태 필터">
                  ${[["all", "전체", counts.total], ["pending", "검토 대기", counts.pending], ["approved", "승인 완료", counts.approved], ["held", "보류", counts.held], ["rejected", "반려", counts.rejected]].map(([key, label, n]) => `<button type="button" class="filter-chip ${reviewFilter === key ? "active" : ""}" data-review-filter="${key}" data-focus-key="filter-${key}" role="tab" aria-selected="${reviewFilter === key}">${label} <span>${n}</span></button>`).join("")}
                </div>
                ${filtered.length ? filtered.map((item) => serviceCardHTML(selectedCaseId, item, editable)).join("") : `<p class="muted-text">이 필터에 해당하는 추천 서비스가 없어요.</p>`}
                ${services.length ? `<div class="action-bar" id="review-action-bar">
                  <div class="action-buttons">
                    <button type="button" class="btn btn-primary v3-primary-action" data-action="approve" data-focus-key="approve-btn" ${validation.approveDisabled || !editable ? "disabled" : ""}>${icon("send", 18)}선택한 서비스 ${validation.approveCount}개 승인·전달</button>
                    <button type="button" class="btn btn-ghost v3-primary-action" data-action="save" data-focus-key="save-btn" ${validation.saveDisabled || !editable ? "disabled" : ""}>${icon("save", 18)}승인 없이 검토 결과 저장</button>
                  </div>
                  ${validation.approveDisabled && validation.approveReason ? `<p class="action-reason">${icon("info", 15)}<span><strong>승인 안내:</strong> ${esc(validation.approveReason)}</span></p>` : ""}
                  ${validation.saveDisabled && validation.saveReason && validation.saveReason !== validation.approveReason ? `<p class="action-reason">${icon("info", 15)}<span><strong>저장 안내:</strong> ${esc(validation.saveReason)}</span></p>` : ""}
                  <p class="fine-print">${icon("info", 13)}승인한 서비스만 보호자 화면에 표시돼요. 보류·반려한 서비스는 보호자에게 공개되지 않아요.</p>
                </div>` : ""}
              </section>
              <section class="detail-section">
                <h3>4. 주변 복지시설 후보 <span class="sub-count">${places.length}개</span></h3>
                ${places.length ? places.map(placeCardHTML).join("") : `<p class="muted-text">주변 복지시설 후보가 없어요.</p>`}
              </section>
            </div>`
          : `<div class="empty-state"><div class="empty-ico">${icon("spark", 24)}</div><div><p class="empty-title">${review.error ? "검토 건을 불러오지 못했어요" : "왼쪽 목록에서 검토할 케이스를 선택해 주세요"}</p><p class="empty-body">${esc(review.error || "검토 대기 건은 케이스 목록에서 선택할 수 있어요.")}</p></div></div>`;
        main.innerHTML = `
          <div class="review-banner">${icon("spark", 22)}<div><strong>AI가 제안한 서비스와 데이터 근거를 검토해 주세요</strong><span>실서버 추천 결과예요. 승인한 서비스만 보호자에게 전달되며, 보류·반려한 서비스는 공개되지 않아요.</span></div></div>
          <div class="count-cards">
            <div class="count-card"><span>검토 대기</span><strong>${counts.pending}<small>개</small></strong><em>추천 서비스 ${counts.total}개 중</em></div>
            <div class="count-card ok"><span>승인 완료</span><strong>${counts.approved}<small>개</small></strong><em>보호자에게 전달된 서비스</em></div>
            <div class="count-card warn"><span>보류·반려</span><strong>${counts.held + counts.rejected}<small>개</small></strong><em>보류 ${counts.held} · 반려 ${counts.rejected}</em></div>
          </div>
          <div class="review-layout ${hasDetail ? "has-detail" : ""}">
            <div class="review-list-pane">
              <div class="review-list-head"><strong>검토 케이스</strong><span>${(review.cases || []).length}건</span></div>
              ${reviewListHTML()}
            </div>
            <div class="review-detail-pane">${detailHTML}</div>
          </div>`;
        bindReviewEvents();
      }

      function bindReviewEvents() {
        HY.qsa("[data-open-review]", main).forEach((btn) => btn.addEventListener("click", () => HY.go(`#/worker/review/${btn.dataset.openReview}`)));
        HY.qsa("[data-review-filter]", main).forEach((btn) => btn.addEventListener("click", () => { reviewFilter = btn.dataset.reviewFilter; render(); }));
        const back = main.querySelector("[data-back-review-list]");
        if (back) back.addEventListener("click", () => HY.go("#/worker/review"));
        HY.qsa("[data-decision]", main).forEach((btn) =>
          btn.addEventListener("click", () => {
            const caseId = review.selectedCaseId;
            const item = ((review.recs && review.recs.items) || []).find((i) => String(i.id) === String(btn.dataset.itemId));
            if (!item) return;
            const d = getDraft(caseId, item);
            d.decision = btn.dataset.decision;
            render();
          })
        );
        HY.qsa("[data-reason-code]", main).forEach((sel) =>
          sel.addEventListener("change", () => {
            const caseId = review.selectedCaseId;
            const item = ((review.recs && review.recs.items) || []).find((i) => String(i.id) === String(sel.dataset.itemId));
            if (!item) return;
            getDraft(caseId, item).reasonCode = sel.value;
            render();
          })
        );
        HY.qsa("[data-reason-text]", main).forEach((inp) =>
          inp.addEventListener("input", () => {
            const caseId = review.selectedCaseId;
            const item = ((review.recs && review.recs.items) || []).find((i) => String(i.id) === String(inp.dataset.itemId));
            if (item) getDraft(caseId, item).reasonText = inp.value;
          })
        );
        HY.qsa("[data-guardian-message]", main).forEach((ta) =>
          ta.addEventListener("input", () => {
            const caseId = review.selectedCaseId;
            const item = ((review.recs && review.recs.items) || []).find((i) => String(i.id) === String(ta.dataset.itemId));
            if (item) getDraft(caseId, item).guardianMessage = ta.value;
          })
        );
        const approveBtn = main.querySelector('[data-action="approve"]');
        if (approveBtn) approveBtn.addEventListener("click", () => submitReview("approve"));
        const saveBtn = main.querySelector('[data-action="save"]');
        if (saveBtn) saveBtn.addEventListener("click", () => submitReview("save"));
        HY.qsa("[data-advance-request]", main).forEach((btn) =>
          btn.addEventListener("click", () => advanceRequest(btn.dataset.advanceRequest, btn.dataset.nextStatus, btn))
        );
      }

      async function submitReview(mode) {
        if (reviewBusy) return;
        const caseId = review.selectedCaseId;
        const services = ((review.recs && review.recs.items) || []).filter((i) => i.kind === "service");
        const validation = validateServiceDrafts(caseId, services);
        if (mode === "approve" && validation.approveDisabled) {
          HY.toast(validation.approveReason || "승인할 수 없어요.", "warn");
          return;
        }
        if (mode === "save" && validation.saveDisabled) {
          HY.toast(validation.saveReason || "저장할 수 없어요.", "warn");
          return;
        }
        const approved = services.filter((i) => getDraft(caseId, i).decision === "approved");
        const held = services.filter((i) => getDraft(caseId, i).decision === "held");
        const rejected = services.filter((i) => getDraft(caseId, i).decision === "rejected");
        const c = review.caseData || {};
        const body = `<div class="confirm-box">
          <p><strong>대상자</strong> ${esc(c.alias || "")} (${esc(HY.fmtAge(c.age))} · ${esc(c.dong || "")})</p>
          <p><strong>케이스</strong> #${esc(c.id)} · ${esc(c.trigger || "")}</p>
          ${mode === "approve" ? `<div class="confirm-services"><strong>보호자에게 전달할 승인 서비스 ${approved.length}개</strong><ul>${approved.map((i) => `<li><b>${esc(i.name)}</b><span>${esc((getDraft(caseId, i).guardianMessage || "").trim())}</span></li>`).join("")}</ul></div>` : `<div class="confirm-services"><strong>승인 없이 저장할 검토 결과</strong><p>보류 ${held.length}개 · 반려 ${rejected.length}개</p></div>`}
          ${held.length ? `<p><strong>보류</strong> ${held.map((i) => esc(i.name)).join(", ")}</p>` : ""}
          ${rejected.length ? `<p><strong>반려</strong> ${rejected.map((i) => esc(i.name)).join(", ")}</p>` : ""}
          <p class="confirm-note">${icon("info", 14)}${mode === "approve" ? "승인한 서비스만 보호자 화면에 표시돼요. 실제 지원 자격이 확정되는 것은 아니며 이용 조건 확인이 필요해요." : "보류·반려한 서비스는 보호자에게 공개되지 않아요."}</p>
        </div>`;
        const ok = await HY.modal({
          title: mode === "approve" ? "승인하고 보호자에게 전달할까요?" : "승인 없이 검토 결과를 저장할까요?",
          wide: true,
          body,
          confirmLabel: mode === "approve" ? "승인·전달" : "검토 결과 저장",
          cancelLabel: "취소",
        });
        if (!ok) return;
        reviewBusy = true;
        reviewNotice = "";
        reviewError = "";
        render();
        try {
          // 다른 담당자가 먼저 처리했는지 최신 상태를 다시 확인한다.
          const fresh = await HY.api(`/cases/${encodeURIComponent(caseId)}/recommendations`);
          const freshItems = (fresh && fresh.items) || [];
          const changed = services.some((i) => {
            const f = freshItems.find((x) => x.id === i.id);
            const beforeId = i.review ? i.review.id : null;
            const afterId = f && f.review ? f.review.id : null;
            return !f || beforeId !== afterId;
          });
          if (changed) {
            review.recs = fresh;
            drafts[caseId] = {};
            reviewError = "다른 담당자가 먼저 처리했거나 추천 내용이 바뀌었습니다. 최신 내용을 다시 확인해 주세요.";
            reviewBusy = false;
            render();
            await HY.modal({ title: "최신 내용을 다시 확인해 주세요", body: `<p>${esc(reviewError)}</p><p>기존 선택으로 처리하지 않았어요. 최신 내용을 확인한 뒤 다시 선택해 주세요.</p>`, confirmLabel: "확인", hideCancel: true });
            return;
          }
          const errors = [];
          for (const item of services) {
            const d = getDraft(caseId, item);
            const reason = reasonText(d);
            const payload = { action: d.decision, reason, guardian_message: d.decision === "approved" ? (d.guardianMessage || "").trim() : (d.guardianMessage || "").trim() || null };
            try {
              await HY.api(`/recommendations/${encodeURIComponent(item.id)}/review`, { method: "POST", body: payload });
            } catch (err) {
              errors.push(`${item.name}: ${err && err.message ? err.message : "처리에 실패했어요."}`);
            }
          }
          drafts[caseId] = {};
          await loadReviewCase(caseId, false);
          if (errors.length) {
            reviewError = `일부 서비스 처리에 실패했어요. ${errors.join(" / ")}`;
            HY.toast("일부 서비스 처리에 실패했어요. 화면의 최신 상태를 확인해 주세요.", "error");
          } else {
            reviewNotice = mode === "approve" ? "승인·전달과 검토 결과를 저장했어요." : "승인 없이 검토 결과를 저장했어요.";
            HY.toast(mode === "approve" ? "승인한 서비스를 보호자에게 전달했어요." : "검토 결과를 저장했어요.", "success");
          }
        } catch (err) {
          reviewError = HY.errorText(err);
          HY.toast(reviewError, "error");
        } finally {
          reviewBusy = false;
          if (!destroyed) render();
        }
      }

      async function advanceRequest(requestId, nextStatus, btn) {
        if (!requestId || !nextStatus) return;
        const noteEl = main.querySelector(`[data-request-note="${requestId}"]`);
        const note = noteEl ? noteEl.value.trim() : "";
        await HY.withBusy(btn, async () => {
          try {
            await HY.api(`/service-requests/${encodeURIComponent(requestId)}`, { method: "PATCH", body: { status: nextStatus, note: note || null } });
            HY.toast("신청 진행 상태를 변경했어요.", "success");
            if (pageOf() === "review" && review.selectedCaseId) await loadReviewCase(review.selectedCaseId, false);
            else if (pageOf() === "requests") await loadRequests(false);
            else render();
          } catch (err) {
            HY.toast(err && err.message ? err.message : "상태를 변경하지 못했어요.", "error");
          }
        });
      }

      /* ------------------------------------------------------ requests page */
      async function loadRequests(silent) {
        if (requests.loading) return;
        requests.loading = true;
        requests.error = "";
        try {
          const casesRes = await HY.api("/cases");
          const cases = (casesRes && casesRes.items) || [];
          const all = [];
          for (const c of cases) {
            try {
              const r = await HY.api(`/cases/${c.id}/recommendations`);
              ((r && r.items) || []).forEach((item) => {
                if (item.request) all.push({ caseItem: c, item, request: item.request });
              });
            } catch (e) {
              /* 개별 케이스 실패는 전체를 막지 않는다 */
            }
          }
          for (const row of all) {
            try {
              const detail = await HY.api(`/service-requests/${row.request.id}`);
              row.request = detail;
            } catch (e) {
              /* 상세 이력이 없어도 목록은 표시 */
            }
          }
          requests.items = all;
        } catch (err) {
          requests.error = HY.errorText(err);
          requests.items = [];
        }
        requests.loading = false;
        if (!destroyed) {
          const hash = JSON.stringify(requests.items);
          if (!silent || lastHash.requests !== hash) {
            lastHash.requests = hash;
            render();
          }
        }
      }

      function renderRequests() {
        if (!requests.items && !requests.error && !requests.loading) {
          loadRequests(false);
          main.innerHTML = `<div class="loading-block"><span class="spinner"></span>신청 도움 요청을 불러오는 중…</div>`;
          return;
        }
        const items = requests.items || [];
        main.innerHTML = `
          <div class="callout callout-soft">${icon("info", 16)}<div><strong>보호자 신청 도움 요청</strong><p>보호자가 승인된 서비스 상세에서 신청 도움을 요청하면 서버에 1건만 기록돼요. 서로 다른 기기·브라우저에서도 같은 요청과 진행 상태를 확인할 수 있어요.</p></div></div>
          <section class="panel">
            <div class="panel-head"><div><h3>요청 목록</h3><p>총 ${items.length}건</p></div></div>
            ${requests.error ? `<div class="blocked-card"><strong>${icon("alert", 18)}요청을 불러오지 못했어요</strong><p>${esc(requests.error)}</p></div>` : items.length ? `<div class="request-list">${items.map(({ caseItem, item, request }) => `<article class="request-card-v3">
              <div class="request-card-head"><strong>${esc(caseItem.alias)} · ${esc(item.name)}</strong>${requestPill(request)}</div>
              <p class="request-card-meta">${icon("user", 14)}케이스 #${esc(caseItem.id)} · ${icon("clock", 14)}요청 시각 ${esc(HY.fmtDateTime(request.help_requested_at || request.created_at))}</p>
              ${request.note ? `<p class="request-card-note">처리 메모: ${esc(request.note)}</p>` : ""}
              ${(request.history || []).length ? `<ol class="request-history">${request.history.map((h) => `<li><strong>${esc((HY.REQUEST_STATUS_LABELS[h.status] || {}).label || h.status)}</strong><span>${esc(HY.fmtDateTime(h.occurred_at))}${h.note ? ` · ${esc(h.note)}` : ""}</span></li>`).join("")}</ol>` : ""}
              <div class="request-card-actions">${requestActionsHTML(request)}<button type="button" class="btn btn-ghost btn-sm" data-open-review="${caseItem.id}">같은 검토 건 열기 ${icon("arrowRight", 14)}</button></div>
            </article>`).join("")}</div>` : `<div class="empty-state"><div class="empty-ico">${icon("handHeart", 24)}</div><div><p class="empty-title">아직 신청 도움 요청이 없어요</p><p class="empty-body">보호자가 승인된 서비스에서 ‘신청 도움 요청’을 누르면 이곳에 표시돼요.</p></div></div>`}
          </section>`;
        HY.qsa("[data-open-review]", main).forEach((btn) => btn.addEventListener("click", () => HY.go(`#/worker/review/${btn.dataset.openReview}`)));
        HY.qsa("[data-advance-request]", main).forEach((btn) => btn.addEventListener("click", () => advanceRequest(btn.dataset.advanceRequest, btn.dataset.nextStatus, btn)));
      }

      /* ------------------------------------------------------ cases page */
      function renderCases() {
        const cases = (today.cases || (review.cases || []));
        if (!today.cases && !today.casesError && !today.loading) {
          loadToday(false);
          main.innerHTML = `<div class="loading-block"><span class="spinner"></span>케이스 목록을 불러오는 중…</div>`;
          return;
        }
        main.innerHTML = `
          <div class="callout callout-soft">${icon("info", 16)}<div><strong>케이스 목록</strong><p>실서버 GET /cases · 케이스를 열면 활동 변화·돌봄 필요도·AI 추천 검토·신청 연계를 한 화면에서 확인할 수 있어요.</p></div></div>
          <section class="panel">
            <div class="panel-head"><div><h3>진행 중 케이스</h3><p>총 ${cases.length}건</p></div></div>
            ${today.casesError ? `<div class="blocked-card"><strong>${icon("alert", 18)}케이스를 불러오지 못했어요</strong><p>${esc(today.casesError)}</p></div>` : cases.length ? `<div class="case-list-v3">${cases.map((c) => `<button type="button" class="case-row-v3" data-open-case="${c.id}"><div><strong>${esc(c.alias)}</strong><span class="muted-text">${esc(c.trigger || "확인 필요")} · ${esc(HY.fmtDateTime(c.opened_at))}</span></div><div class="case-row-pills">${caseStatusPill(c.status)}${c.score !== null && c.score !== undefined ? HY.pill(`${c.score}점 · ${levelLabel(c.level)}`, levelTone(c.level)) : ""}</div><p class="case-row-change">${esc((c.reasons && c.reasons[0] && (c.reasons[0].note || c.reasons[0].kind)) || "사유 정보 없음")}</p><span class="btn btn-primary btn-sm">케이스 열기 ${icon("arrowRight", 14)}</span></button>`).join("")}</div>` : `<div class="empty-state"><div class="empty-ico">${icon("folder", 24)}</div><div><p class="empty-title">진행 중인 케이스가 없어요</p><p class="empty-body">활동량 급감 등 변화가 감지되면 이곳에 표시돼요.</p></div></div>`}
          </section>`;
        HY.qsa("[data-open-case]", main).forEach((btn) => btn.addEventListener("click", () => HY.go(`#/worker/case/${btn.dataset.openCase}`)));
      }

      /* ------------------------------------------------------ tools page */
      async function loadToolsStatus() {
        try {
          const [casesRes, liveRes] = await Promise.all([HY.api("/cases"), HY.api("/elders/9/live")]);
          const cases = (casesRes && casesRes.items) || [];
          const summaries = [];
          for (const c of cases) {
            try {
              const r = await HY.api(`/cases/${c.id}/recommendations`);
              const items = (r && r.items) || [];
              const services = items.filter((i) => i.kind === "service");
              summaries.push({
                id: c.id,
                alias: c.alias,
                status: c.status,
                services: services.length,
                pending: services.filter((i) => !i.review_status || i.review_status === "pending").length,
                approved: services.filter((i) => i.review_status === "approved").length,
                held: services.filter((i) => i.review_status === "held").length,
                rejected: services.filter((i) => i.review_status === "rejected").length,
                requests: items.filter((i) => i.request).length,
                places: items.filter((i) => i.kind === "place").length,
              });
            } catch (e) {
              summaries.push({ id: c.id, alias: c.alias, status: c.status, error: HY.errorText(e) });
            }
          }
          toolsStatus = { cases: summaries, live9: liveRes };
        } catch (err) {
          toolsStatus = { error: HY.errorText(err) };
        }
        if (!destroyed) render();
      }

      async function checkRealApi(kind, btn) {
        await HY.withBusy(btn, async () => {
          try {
            let res;
            let title;
            if (kind === "cases") {
              res = await HY.api("/cases");
              title = "실서버 GET /cases";
              toolsResult = { title, text: `케이스 ${(res.items || []).length}건`, tone: "info" };
            } else if (kind === "score") {
              res = await HY.api("/elders/2/score");
              title = "실서버 GET /elders/2/score";
              const disp = scoreDisplay(res);
              toolsResult = { title, text: `돌봄 필요도 ${disp.label}${disp.confirmed ? " (확정)" : disp.range ? " (가능 범위)" : ""} · 확인 필요: ${missingLabels(disp.missing).join(", ") || "없음"}`, tone: disp.confirmed ? "ok" : "info" };
            } else if (kind === "live9") {
              res = await HY.api("/elders/9/live");
              title = "실서버 GET /elders/9/live";
              toolsResult = { title, text: res.received_at ? `수신 시각 ${HY.fmtDateTime(res.received_at)} · 출처 ${res.source}` : "received_at:null → 미수신 (0걸음·활동 감소로 해석하지 않음)", tone: res.received_at ? "ok" : "info" };
            } else if (kind === "welfare") {
              res = await HY.api("/welfare/services");
              title = "실서버 GET /welfare/services";
              toolsResult = { title, text: `서비스 ${(res.items || []).length}건 · 캐시 ${res.cache || "—"} · 조회 시각 ${res.fetched_at ? HY.fmtDateTime(res.fetched_at) : "없음"}`, tone: (res.items || []).length ? "ok" : "info" };
            } else if (kind === "places") {
              res = await HY.api("/places/nearby?elder_id=2");
              title = "실서버 GET /places/nearby?elder_id=2";
              toolsResult = { title, text: `시설 ${(res.items || []).length}건 · 캐시 ${res.cache || "—"}`, tone: (res.items || []).length ? "ok" : "info" };
            } else {
              res = await HY.api("/weather/alerts");
              title = "실서버 GET /weather/alerts";
              toolsResult = { title, text: `특보 ${(res.items || []).length}건 · 캐시 ${res.cache || "—"}`, tone: "info" };
            }
          } catch (err) {
            toolsResult = { title: "실서버 조회 실패", text: HY.errorText(err), tone: "bad" };
          }
          if (!destroyed) render();
        });
      }

      function renderTools() {
        if (!toolsStatus) {
          loadToolsStatus();
          main.innerHTML = `<div class="loading-block"><span class="spinner"></span>실서버 상태를 확인하는 중…</div>`;
          return;
        }
        const cases = toolsStatus.cases || [];
        const live9 = toolsStatus.live9;
        main.innerHTML = `
          <div class="tools-grid">
            <section class="panel">
              <div class="panel-head"><div><h3>발표 시나리오</h3><p>실서버 데이터 기준으로 진행해요.</p></div><span class="badge badge-demo">실서버 연동</span></div>
              <div class="scenario-table">
                <div><strong>핵심 시나리오</strong><span>어르신 B 활동량 급감(평소 4,000걸음 → 최근 1,900/1,850걸음) → AI 추천 서비스 검토·승인 → 보호자 알림·상세 → 공식 신청 페이지 이동 또는 신청 도움 요청 → 담당 복지사 진행 상태 관리</span></div>
                <div><strong>추가 시나리오</strong><span>시연자(9번) 센서 수신 중단 → 실시간 센서 화면에서 ‘미수신’ 표시. 수신이 없으면 0걸음·활동 감소로 해석하지 않고 압력 값도 만들지 않아요.</span></div>
                <div><strong>가상 시연 표시</strong><span>어르신 B의 활동 데이터는 ‘가상 일별 기록’이며 케이스 사유에 ‘수동 예시 입력(자동 탐지 아님)’이 표시돼요. 실측 센서 참고 추론은 ‘미검증’으로 표시돼요.</span></div>
              </div>
              <div class="callout callout-soft" style="margin-top:10px">${icon("info", 16)}<div><strong>발표 전 시연 상태 초기화</strong><p>터미널에서 <code>./v3_runtime/reset_demo_state.sh</code>를 실행하면 케이스 6의 추천 검토·신청 도움 요청이 초기 상태(검토 대기)로 돌아가요. 실서버 데이터(대상자·동의·위치·공공데이터)는 유지돼요.</p></div></div>
            </section>
            <section class="panel">
              <div class="panel-head"><div><h3>현재 실서버 상태</h3><p>실서버 GET /cases · /cases/{id}/recommendations · /elders/9/live</p></div></div>
              ${toolsStatus.error ? `<div class="blocked-card"><strong>${icon("alert", 18)}상태를 불러오지 못했어요</strong><p>${esc(toolsStatus.error)}</p></div>` : cases.length ? `<div class="tool-rows">${cases.map((c) => `<div class="tool-row"><div><strong>${esc(c.alias)} · 케이스 #${esc(c.id)}</strong><span class="muted-text">${esc(c.error || `추천 서비스 ${c.services}개 · 주변 시설 ${c.places}개`)}</span></div>${c.error ? HY.pill("조회 실패", "bad") : `${HY.pill(`검토 대기 ${c.pending}`, "info")}${HY.pill(`승인 ${c.approved}`, "ok")}${HY.pill(`보류 ${c.held} · 반려 ${c.rejected}`, "muted")}${HY.pill(`도움 요청 ${c.requests}`, "warn")}`}</div>`).join("")}</div>` : `<p class="muted-text">케이스가 없어요.</p>`}
              <div class="detail-subsection"><h4>시연자 9번 실시간 수신</h4>${live9 ? `<p class="v3-body-text">${live9.received_at ? `수신 시각 ${esc(HY.fmtDateTime(live9.received_at))} · 출처 ${esc(live9.source)}` : "수신 시각 없음(미수신) · received_at:null — 0걸음·활동 감소로 해석하지 않아요."}</p>` : `<p class="muted-text">확인 중…</p>`}</div>
            </section>
            <section class="panel">
              <div class="panel-head"><div><h3>실서버 연동 확인</h3><p>실제 백엔드(v3)에 호출해 응답을 확인해요. 오류가 나도 예시 결과로 바꾸지 않아요.</p></div></div>
              <div class="tool-actions">
                <button type="button" class="btn btn-ghost" data-real-api="cases">${icon("folder", 16)}케이스 조회</button>
                <button type="button" class="btn btn-ghost" data-real-api="score">${icon("barChart", 16)}어르신 B 돌봄 필요도</button>
                <button type="button" class="btn btn-ghost" data-real-api="live9">${icon("radio", 16)}시연자 실시간 수신</button>
                <button type="button" class="btn btn-ghost" data-real-api="welfare">${icon("file", 16)}공공데이터 서비스</button>
                <button type="button" class="btn btn-ghost" data-real-api="places">${icon("pin", 16)}주변 복지시설</button>
                <button type="button" class="btn btn-ghost" data-real-api="weather">${icon("alert", 16)}날씨 특보</button>
              </div>
              ${toolsResult.title ? `<div class="inline-${toolsResult.tone === "bad" ? "error" : toolsResult.tone === "ok" ? "success" : "info"}" role="status">${icon(toolsResult.tone === "bad" ? "alert" : "info", 18)}<div><strong>${esc(toolsResult.title)}</strong><span>${esc(toolsResult.text)}</span></div></div>` : ""}
              <ul class="bullet-list tool-notes">
                <li>추천 검토·승인·보호자 신청·신청 도움 요청·진행 상태 관리는 모두 실서버 API에 저장돼요. 서로 다른 기기·브라우저에서도 같은 결과를 확인할 수 있어요.</li>
                <li>안부 확인·어르신 상태 보고·상담 저장·알림/푸시·기기 관리·시연 초기화 API는 현재 실행 중인 v3 서버에 없어 화면에서 “준비 중”으로 표시해요.</li>
                <li>실시간 센서는 <code>GET /elders/{id}/live</code>의 압력(FSR)과 수신 상태만 제공하며, 자이로 시계열은 아직 API에 없어요. 수신이 없으면 압력 값을 만들지 않아요.</li>
              </ul>
            </section>
          </div>`;
        HY.qsa("[data-real-api]", main).forEach((btn) => btn.addEventListener("click", () => checkRealApi(btn.dataset.realApi, btn)));
      }

      /* ------------------------------------------------------ render */
      function render() {
        if (destroyed) return;
        const focus = captureFocus();
        updateChrome();
        updateFallChrome();
        const page = pageOf();
        if (page === "today") renderToday();
        else if (page === "elder") renderElder(currentRoute.params.elderId);
        else if (page === "case") renderCase(currentRoute.params.caseId);
        else if (page === "review") renderReview();
        else if (page === "requests") renderRequests();
        else if (page === "cases") renderCases();
        else if (page === "tools") renderTools();
        else renderToday();
        restoreFocus(focus);
      }

      async function refreshCurrent(force) {
        if (destroyed || document.hidden) return;
        const page = pageOf();
        if (page === "today" || page === "cases") await loadToday(!force);
        else if (page === "elder" && currentRoute.params.elderId) await loadElder(currentRoute.params.elderId, !force);
        else if (page === "case" && currentRoute.params.caseId) await loadCase(currentRoute.params.caseId, !force);
        else if (page === "review") {
          if (review.selectedCaseId) await loadReviewCase(review.selectedCaseId, !force);
          else await loadReviewCases(currentRoute.params.caseId || null, !force);
        } else if (page === "requests") await loadRequests(!force);
        else if (page === "tools") await loadToolsStatus();
      }

      render();
      refreshTimer = window.setInterval(() => refreshCurrent(false), 5000);
      fallPoll = HY.fall.startPoll(() => loadFallEvents(true), 1000);

      return {
        update(nextRoute) {
          currentRoute = nextRoute || { params: { page: "today" } };
          reviewNotice = "";
          reviewError = "";
          if (pageOf() === "review") {
            const caseId = currentRoute.params.caseId || null;
            if (caseId && review.cases) {
              review.selectedCaseId = caseId;
              loadReviewCase(caseId, false);
            } else if (!review.cases) {
              loadReviewCases(caseId, false);
            } else {
              render();
            }
          } else if (pageOf() === "requests") {
            loadRequests(false);
            render();
          } else if (pageOf() === "tools") {
            toolsStatus = null;
            render();
          } else {
            render();
          }
          window.scrollTo({ top: 0, behavior: "auto" });
        },
        destroy() {
          destroyed = true;
          if (refreshTimer) window.clearInterval(refreshTimer);
          if (fallPoll) fallPoll.stop();
          document.removeEventListener("click", onDocumentClick);
        },
      };
    },
  };
})();
