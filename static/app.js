/* 효자신 — 앱 부트스트랩·라우터·실시간 polling·복지사 기술 상세 패널 */
(function () {
  "use strict";
  const HY = window.HY;
  const esc = HY.esc;
  const withBusy = HY.withBusy;

  const root = document.getElementById("app");

  /* ------------------------------------------------------------- routing */
  function parseHash() {
    const raw = location.hash.replace(/^#\/?/, "");
    const [pathPart, queryPart] = raw.split("?");
    const segs = pathPart.split("/").filter(Boolean);
    const params = {};
    new URLSearchParams(queryPart || "").forEach((v, k) => {
      params[k] = v;
    });
    if (!segs.length || segs[0] === "login") return { name: "login", params };
    if (segs[0] === "elder") return { name: "elder", params };
    if (segs[0] === "guardian") return { name: "guardian", params };
    if (segs[0] === "worker") {
      if (segs[1] === "trends") return { name: "worker", params: Object.assign({}, params, { page: "trends" }) };
      if (segs[1] === "cases") {
        if (segs[2]) return { name: "worker", params: Object.assign({}, params, { page: "case", participantId: decodeURIComponent(segs[2]) }) };
        return { name: "worker", params: Object.assign({}, params, { page: "cases" }) };
      }
      if (segs[1] === "participant" && segs[2]) {
        const pid = decodeURIComponent(segs[2]);
        const tab = params.tab;
        // 이전 주소 호환
        if (tab === "case" || tab === "welfare") return { name: "worker", params: Object.assign({}, params, { page: "case", participantId: pid }), redirect: `#/worker/cases/${encodeURIComponent(pid)}` };
        if (tab === "realtime") return { name: "worker", params: Object.assign({}, params, { page: "realtime", participant: pid }), redirect: `#/worker/realtime?participant=${encodeURIComponent(pid)}` };
        const analysis = params.view === "analysis" || (tab && ["activity", "stability", "anomalies"].includes(tab));
        return { name: "worker", params: Object.assign({}, params, { page: "participant", participantId: pid, view: analysis ? "analysis" : "summary" }) };
      }
      if (segs[1] === "realtime") return { name: "worker", params: Object.assign({}, params, { page: "realtime" }) };
      if (segs[1] === "fall") return { name: "worker", params: Object.assign({}, params, { page: "fall" }) };
      return { name: "worker", params: Object.assign({}, params, { page: "today" }) };
    }
    return { name: "login", params };
  }

  function roleHome(role) {
    if (role === "elder") return "#/elder";
    if (role === "guardian") return "#/guardian";
    return "#/worker";
  }

  async function mountView(name, route) {
    if (HY.state.view && typeof HY.state.view.destroy === "function") {
      try {
        HY.state.view.destroy();
      } catch (e) {
        /* ignore */
      }
    }
    HY.state.view = null;
    root.innerHTML = "";
    document.body.dataset.role = name === "worker" ? "worker" : name;
    const view = HY.views[name];
    if (!view) {
      root.innerHTML = `<div class="fatal-screen"><h1>화면을 찾을 수 없어요</h1></div>`;
      return;
    }
    try {
      const handle = await view.mount(root, route);
      if (handle) {
        handle.routeName = name;
        HY.state.view = handle;
      }
    } catch (err) {
      root.innerHTML = `<div class="fatal-screen"><h1>화면을 불러오지 못했어요</h1><p>${esc(err.message || "알 수 없는 오류")}</p><button class="btn btn-primary" onclick="location.reload()">다시 시도</button></div>`;
    }
  }

  async function navigate() {
    const route = parseHash();
    HY.state.route = route;
    const account = HY.state.account;
    if (!account) {
      if (HY.state.view && HY.state.view.routeName === "login") return;
      stopPolling();
      await mountView("login", route);
      return;
    }
    const role = account.role;
    const expected = role === "social_worker" ? "worker" : role;
    if (route.name !== expected) {
      const target = roleHome(role);
      if (location.hash !== target) {
        location.hash = target;
        return;
      }
      route.name = expected;
    }
    if (route.redirect) {
      if (location.hash !== route.redirect) {
        location.replace(route.redirect);
        return;
      }
    }
    if (HY.state.view && HY.state.view.routeName === expected && typeof HY.state.view.update === "function") {
      HY.state.view.update(route);
      return;
    }
    await mountView(expected, route);
    if (!HY.state.pollTimer) startPolling();
    else pollOnce();
  }

  /* ------------------------------------------------------------- polling */
  function updateLiveIndicator(ok, err) {
    const el = document.getElementById("live-indicator");
    if (!el) return;
    if (ok) {
      el.className = "live-indicator ok";
      el.innerHTML = `<i class="live-dot"></i><span>실시간 연결</span>`;
    } else {
      el.className = "live-indicator bad";
      el.innerHTML = `<i class="live-dot"></i><span>${esc(err && err.status === 403 ? "공유 중단" : "연결 재시도 중")}</span>`;
    }
  }

  async function pollOnce() {
    if (!HY.state.account || HY.state.polling) return;
    HY.state.polling = true;
    try {
      const data = await HY.api("/api/realtime", { skipAuthRedirect: true });
      HY.state.rt = data;
      HY.state.rtAt = Date.now();
      HY.state.rtError = null;
      updateLiveIndicator(true);
      if (HY.state.view && typeof HY.state.view.onRealtime === "function") {
        try {
          HY.state.view.onRealtime(data);
        } catch (e) {
          console.error("realtime render error", e);
        }
      }
    } catch (err) {
      HY.state.rtError = err;
      if (err.status === 401) {
        HY.onUnauthorized();
        return;
      }
      updateLiveIndicator(false, err);
      if (HY.state.view && typeof HY.state.view.onRealtimeError === "function") {
        HY.state.view.onRealtimeError(err);
      }
    } finally {
      HY.state.polling = false;
    }
  }

  function startPolling() {
    stopPolling();
    HY.state.pollTimer = window.setInterval(pollOnce, 1000);
    pollOnce();
  }

  function stopPolling() {
    if (HY.state.pollTimer) {
      window.clearInterval(HY.state.pollTimer);
      HY.state.pollTimer = null;
    }
  }

  HY.onLoggedIn = function (account) {
    HY.state.account = account;
    const target = roleHome(account.role);
    if (location.hash === target) navigate();
    else location.hash = target;
  };

  HY.onUnauthorized = function () {
    if (!HY.state.account) return;
    stopPolling();
    HY.state.account = null;
    HY.state.rt = null;
    HY.state.view = null;
    HY.toast("로그인이 만료되었어요. 다시 로그인해 주세요.", "warn");
    if (location.hash !== "#/login") location.hash = "#/login";
    else navigate();
  };

  HY.logout = async function () {
    try {
      await HY.api("/api/logout", { method: "POST", skipAuthRedirect: true });
    } catch (e) {
      /* ignore */
    }
    stopPolling();
    HY.state.account = null;
    HY.state.rt = null;
    HY.state.view = null;
    if (location.hash !== "#/login") location.hash = "#/login";
    else navigate();
  };

  HY.go = function (hash) {
    if (location.hash === hash) navigate();
    else location.hash = hash;
  };

  /* ------------------------------------------- 복지사 기술 상세 패널 */
  const MODEL_ORDER = ["cnn_lstm", "cnn1d", "xgb", "lr"];

  function mag(p) {
    return Math.sqrt(Number(p.ax || 0) ** 2 + Number(p.ay || 0) ** 2 + Number(p.az || 0) ** 2);
  }
  function gmag(p) {
    return Math.sqrt(Number(p.gx || 0) ** 2 + Number(p.gy || 0) ** 2 + Number(p.gz || 0) ** 2);
  }
  function seriesPoints(list, fn) {
    return (list || [])
      .filter((p) => p && p.rel_ms !== null && p.rel_ms !== undefined)
      .map((p) => ({ x: Number(p.rel_ms) / 1000, y: fn(p) }));
  }
  function legend(items) {
    return `<div class="chart-legend">${items.map((it) => `<span class="legend-item"><i style="background:${it.color}"></i>${esc(it.name)}</span>`).join("")}</div>`;
  }

  function renderModelTable(snap) {
    const models = snap.ml_models || {};
    const keys = MODEL_ORDER.filter((k) => models[k]);
    Object.keys(models).forEach((k) => {
      if (!keys.includes(k)) keys.push(k);
    });
    if (!keys.length) return `<p class="muted-text">모델 추론 결과가 없어요.</p>`;
    const agreement = snap.model_agreement || {};
    let agreeLine = "";
    if (agreement.all_agree && Object.keys(agreement.predicted_labels || {}).length) {
      agreeLine = `<span class="pill pill-ok">${HY.icon("check", 13)}${Object.keys(agreement.predicted_labels).length}개 모델 모두 일치</span>`;
    } else if (agreement.disagreement) {
      agreeLine = `<span class="pill pill-warn">${HY.icon("alert", 13)}모델 의견 불일치 · ${esc((agreement.disagreeing_models || []).join(", "))}</span>`;
    } else {
      agreeLine = `<span class="pill pill-muted">${HY.icon("info", 13)}일치 여부 확인 불가</span>`;
    }
    const rows = keys
      .map((k) => {
        const m = models[k] || {};
        const isActive = k === snap.active_model;
        const probs = m.probabilities || {};
        const pred = m.prediction_status === "predicted" && m.label_ko ? m.label_ko : "보류";
        const predCls = m.prediction_status === "predicted" ? (m.label === "walking" ? "ok" : "info") : "warn";
        const statusText = m.prediction_status === "predicted" ? m.note || "추론 완료" : m.note || (m.hold_reason ? `보류 (${m.hold_reason})` : "실행되지 않음");
        return `<tr class="${isActive ? "row-active" : ""}">
          <td><strong>${esc(m.model_label || k)}</strong>${isActive ? ' <span class="mini-badge">활성</span>' : ""}<span class="model-ver">${esc(m.model_version || "")}</span></td>
          <td><span class="pill pill-${predCls}">${esc(pred)}</span></td>
          <td class="num">${probs.walking !== undefined ? HY.fmtProb(probs.walking) : '<span class="unmeasured">—</span>'}</td>
          <td class="num">${probs.standing !== undefined ? HY.fmtProb(probs.standing) : '<span class="unmeasured">—</span>'}</td>
          <td class="num">${m.inference_ms !== null && m.inference_ms !== undefined ? HY.fmtMs(m.inference_ms, 2) : '<span class="unmeasured">—</span>'}</td>
          <td class="note-cell">${esc(statusText)}</td>
        </tr>`;
      })
      .join("");
    return `
      <div class="table-head-row">
        <h3 class="sub-title">모델별 실시간 추론 비교</h3>
        <div class="table-head-badges">${agreeLine}<span class="pill pill-soft">활성 모델: ${esc(snap.active_model_label || snap.active_model || "—")}</span></div>
      </div>
      <div class="table-scroll">
        <table class="data-table model-table">
          <thead><tr><th>모델</th><th>예측</th><th class="num">걷기 확률</th><th class="num">서 있기 확률</th><th class="num">추론 시간</th><th>상태·비고</th></tr></thead>
          <tbody>${rows}</tbody>
        </table>
      </div>`;
  }

  function renderGaitGrid(snap) {
    const g = snap.gait_features || {};
    const ct = g.contact_time_ms || {};
    const alt = g.alternating_step_interval_ms || {};
    const hb = g.heel_to_ball_ms || {};
    const val = (v, suffix) => (v === null || v === undefined ? '<span class="unmeasured">미측정</span>' : `${HY.fmtNum(v, 1)}${suffix || ""}`);
    return `
      <div class="gait-grid">
        <div><span>검출 걸음 (세션)</span><strong>${g.steps && g.steps.total !== null && g.steps.total !== undefined ? `${HY.fmtInt(g.steps.total)}걸음` : '<span class="unmeasured">미측정</span>'}</strong></div>
        <div><span>왼발 평균 접지 시간</span><strong>${val(ct.left && ct.left.mean_ms, "ms")}</strong></div>
        <div><span>오른발 평균 접지 시간</span><strong>${val(ct.right && ct.right.mean_ms, "ms")}</strong></div>
        <div><span>양발 번갈아 걸음 간격</span><strong>${val(alt.mean_ms, "ms")}</strong></div>
        <div><span>걸음 간격 변동계수 (CV)</span><strong>${val(alt.cv, "")}</strong></div>
        <div><span>좌우 접지 시간 비대칭</span><strong>${val(g.contact_time_asymmetry_pct, "%")}</strong></div>
        <div><span>뒤꿈치→발볼 (왼발)</span><strong>${val(hb.left && hb.left.mean_ms, "ms")}</strong></div>
        <div><span>뒤꿈치→발볼 (오른발)</span><strong>${val(hb.right && hb.right.mean_ms, "ms")}</strong></div>
        <div><span>정지 누적 시간</span><strong>${val(g.stationary_seconds, "초")}</strong></div>
      </div>
      ${g.note ? `<p class="fine-print">${HY.icon("info", 13)}${esc(g.note)}</p>` : ""}`;
  }

  function renderPressureSensors(snap) {
    const ps = snap.pressure_sensors;
    if (!ps) return "";
    if (ps.mode !== "adc" && ps.mode !== "mixed") {
      return `<p class="fine-print">${HY.icon("info", 13)}압력센서 원시값 모드: ${esc(ps.mode || "normalized")} · ADC 포화 판정 해당 없음(정규화 입력)</p>`;
    }
    const cells = [];
    ["left", "right"].forEach((side) => {
      ["heel", "ball"].forEach((part) => {
        const s = (ps.sensors && ps.sensors[side] && ps.sensors[side][part]) || {};
        cells.push(`<div class="sensor-cell"><span>${side === "left" ? "왼발" : "오른발"} ${part === "heel" ? "뒤꿈치" : "발볼"}</span><strong>${s.raw_adc !== null && s.raw_adc !== undefined ? `ADC ${HY.fmtInt(s.raw_adc)}` : "—"}</strong><em>${esc(s.saturation_quality || "—")}</em></div>`);
      });
    });
    return `<div class="sensor-grid">${cells.join("")}</div>`;
  }

  HY.renderRealtimeOperator = function (container, snap, opts) {
    if (!container) return;
    opts = opts || {};
    container.setAttribute("data-realtime-slot", opts.slot || "operator");
    if (!snap) {
      container.innerHTML = `<div class="rt-empty large"><span class="rt-empty-ico">${HY.icon("radio", 30)}</span><div><strong>진행 중인 실시간 센서 세션이 없어요</strong><p>아래 <b>SIMUL 공개 데이터 재생</b>을 시작하거나 센서 시뮬레이터를 실행하면 1초 안에 분석 결과가 나타나요.</p></div></div>`;
      return;
    }
    const display = snap.display || {};
    const conn = HY.connectionMeta(snap.connection_status);
    const tone = HY.displayTone(display.state);
    const steps = snap.steps && snap.steps.total !== null && snap.steps.total !== undefined ? snap.steps : null;
    const alerts = snap.alerts || [];
    const reasons = snap.reasons || [];
    const calib = snap.calibration || {};
    const modelRule = snap.model_rule || {};
    const probs = display.probabilities;
    let aiLine = "";
    if (probs && display.label_ko) {
      const p = display.label_ko === "걷기" ? probs.walking : probs.standing;
      aiLine = `${display.model_label || "AI"} · ${display.label_ko} ${HY.fmtProb(p)} · 추론 ${display.inference_ms !== null && display.inference_ms !== undefined ? HY.fmtMs(display.inference_ms, 2) : "—"}`;
    } else if (display.hold_reason) {
      aiLine = `판정 보류 (${display.hold_reason})`;
    }
    const imu = snap.imu_series || {};
    const leftImu = imu.left || [];
    const rightImu = imu.right || [];
    const pressure = snap.pressure || {};
    const pLeft = pressure.left || {};
    const pRight = pressure.right || {};
    const pressureSeries = [
      { name: "왼발 뒤꿈치", color: "#0E9F8E", points: seriesPoints(pLeft.series, (p) => Number(p.heel)) },
      { name: "왼발 발볼", color: "#8FD9CF", points: seriesPoints(pLeft.series, (p) => Number(p.ball)) },
      { name: "오른발 뒤꿈치", color: "#F08A24", points: seriesPoints(pRight.series, (p) => Number(p.heel)) },
      { name: "오른발 발볼", color: "#F6C28B", points: seriesPoints(pRight.series, (p) => Number(p.ball)) },
    ].filter((s) => s.points.length);
    const accelSeries = [
      { name: "왼발 |a|", color: "#0E9F8E", points: seriesPoints(leftImu, mag) },
      { name: "오른발 |a|", color: "#F08A24", points: seriesPoints(rightImu, mag) },
    ].filter((s) => s.points.length);
    const gyroSeries = [
      { name: "왼발 |ω|", color: "#3B82C4", points: seriesPoints(leftImu, gmag) },
      { name: "오른발 |ω|", color: "#7C6BD6", points: seriesPoints(rightImu, gmag) },
    ].filter((s) => s.points.length);
    const history = (snap.activity_history || []).slice(-8).reverse();
    const ruleAgree = modelRule.agreement === true ? `<span class="pill pill-ok">${HY.icon("check", 13)}규칙·모델 일치</span>` : modelRule.agreement === false ? `<span class="pill pill-bad">${HY.icon("alert", 13)}규칙·모델 불일치</span>` : `<span class="pill pill-muted">${HY.icon("info", 13)}규칙 비교 불가</span>`;

    container.innerHTML = `
      <div class="rt-panel">
        <div class="rt-panel-head">
          <div class="rt-now tone-${tone}">
            <span class="rt-now-ico">${HY.icon(display.state === "walking" ? "footsteps" : display.state === "standing" ? "user" : display.state === "disconnected" ? "wifiOff" : "clock", 28)}</span>
            <div><p class="rt-now-label">${esc(display.label || snap.activity_label || "상태 확인 중")}</p><p class="rt-now-sub">${esc(aiLine)}</p></div>
          </div>
          <div class="rt-head-pills">
            <span class="pill pill-${conn.cls}">${HY.icon(conn.icon, 13)}${esc(snap.connection_label || conn.label)}</span>
            <span class="pill pill-soft">${HY.icon("user", 13)}${esc(snap.wear_label || "착용 상태 미확인")}</span>
            <span class="pill pill-soft">${HY.icon("shield", 13)}${esc(snap.quality_label || snap.quality || "—")}</span>
          </div>
        </div>
        <div class="rt-source-row">
          ${HY.sourceBadge(snap.source, snap.source_label)}
          <span class="source-note">${esc(snap.source_note || "")}</span>
          <span class="rt-time">${HY.icon("clock", 13)}마지막 패킷 ${snap.last_packet_at ? esc(HY.relativeTime(snap.last_packet_at)) : "—"} · 세션 ${esc(snap.session_id || "—")}</span>
        </div>
        ${alerts.length ? `<div class="alert-row">${alerts.map((a) => `<span class="pill pill-${a.severity === "bad" || a.severity === "error" ? "bad" : a.severity === "warn" ? "warn" : "info"}">${HY.icon("alert", 13)}${esc(a.label || a.code)}</span>`).join("")}</div>` : ""}
        ${reasons.length ? `<ul class="reason-list">${reasons.map((r) => `<li>${HY.icon("info", 14)}<span>${esc(r)}</span></li>`).join("")}</ul>` : ""}
        <div class="rt-stat-grid">
          <div class="rt-stat"><span>세션 걸음 수 (규칙 기반)</span><strong>${steps ? `${HY.fmtInt(steps.total)}걸음` : '<span class="unmeasured">미측정</span>'}</strong><em>${steps ? `왼발 ${HY.fmtInt(steps.left)} · 오른발 ${HY.fmtInt(steps.right)}` : snap.pressure_available === false ? "압력센서 없음 (IMU 전용)" : "규칙 사용 불가"}</em></div>
          <div class="rt-stat"><span>정지 누적 시간</span><strong>${snap.stationary_seconds !== null && snap.stationary_seconds !== undefined ? `${HY.fmtNum(snap.stationary_seconds, 1)}초` : '<span class="unmeasured">미측정</span>'}</strong><em>유효 ${HY.fmtNum(snap.valid_seconds || 0, 0)}초 · 불충분 ${HY.fmtNum(snap.insufficient_seconds || 0, 0)}초</em></div>
          <div class="rt-stat"><span>수신 패킷</span><strong>${HY.fmtInt(snap.packet_count || 0)}개</strong><em>중복 ${HY.fmtInt(snap.duplicate_count || 0)} · 충돌 ${HY.fmtInt(snap.conflict_count || 0)}</em></div>
          <div class="rt-stat"><span>보정 상태</span><strong>${esc(calib.label || calib.status || "—")}</strong><em>${esc(calib.note || "")}</em></div>
        </div>
        <div class="rt-rule-row">
          ${ruleAgree}
          <span class="pill pill-soft">규칙 상태: ${esc(snap.activity_label || snap.activity_state || "—")}</span>
          <span class="pill pill-soft">모델 비교: ${esc(modelRule.comparison || "—")}</span>
          ${modelRule.reason ? `<span class="source-note">${esc(modelRule.reason)}</span>` : ""}
        </div>
        ${renderModelTable(snap)}
        <div class="chart-grid">
          <div class="chart-card">
            <div class="chart-head"><h3>압력 변화</h3><span class="chart-unit">${snap.pressure_available === false ? "미측정" : "0 ~ 1 (정규화)"}</span></div>
            ${snap.pressure_available === false || !pressureSeries.length ? `<div class="chart-empty">${snap.pressure_available === false ? "미측정 — 압력센서가 없는 데이터예요(IMU 전용 공개 재생)." : "압력 시계열 데이터가 아직 없어요."}</div>` : `${HY.charts.multiLine({ series: pressureSeries, height: 180, yMin: 0, yMax: 1, xUnit: "s", label: "압력 변화 시계열" })}${legend(pressureSeries)}`}
          </div>
          <div class="chart-card">
            <div class="chart-head"><h3>가속도 크기 시계열</h3><span class="chart-unit">m/s² · 최근 60샘플</span></div>
            ${accelSeries.length ? `${HY.charts.multiLine({ series: accelSeries, height: 180, yMin: 0, xUnit: "s", label: "가속도 크기 시계열" })}${legend(accelSeries)}` : `<div class="chart-empty">가속도 시계열 데이터가 없어요.</div>`}
          </div>
          <div class="chart-card">
            <div class="chart-head"><h3>각속도 크기 시계열</h3><span class="chart-unit">rad/s · 최근 60샘플</span></div>
            ${gyroSeries.length ? `${HY.charts.multiLine({ series: gyroSeries, height: 180, yMin: 0, xUnit: "s", label: "각속도 크기 시계열" })}${legend(gyroSeries)}` : `<div class="chart-empty">각속도 시계열 데이터가 없어요.</div>`}
          </div>
        </div>
        <div class="rt-subsection">
          <h3 class="sub-title">보행 특징 (4채널 압력 기반)</h3>
          ${renderGaitGrid(snap)}
          ${renderPressureSensors(snap)}
        </div>
        <div class="rt-subsection">
          <h3 class="sub-title">상태 변화 이력 <span class="sub-count">최근 ${history.length}건</span></h3>
          ${
            history.length
              ? `<div class="table-scroll"><table class="data-table compact"><thead><tr><th>시각</th><th>활동 상태</th><th>모델 판정</th><th>규칙</th><th>보류 사유</th></tr></thead><tbody>${history.map((h) => `<tr><td>${esc(HY.fmtTime(h.at))}</td><td>${esc(h.activity_label || h.activity_state || "—")}</td><td>${esc(h.model_label || "—")}${h.model_label_ko ? ` · ${esc(h.model_label_ko)}` : h.prediction_status === "hold" ? " · 보류" : ""}</td><td>${esc(h.rule_state || "—")}</td><td>${esc(h.hold_reason || "—")}</td></tr>`).join("")}</tbody></table></div>`
              : `<p class="muted-text">아직 상태 변화 이력이 없어요.</p>`
          }
        </div>
      </div>`;
  };

  /* ------------------------------------------- SIMUL 공개 재생 패널 HTML */
  HY.replayPanelHTML = function () {
    return `
      <div class="replay-panel" data-replay-panel>
        <div class="replay-head">
          <div>
            <h3 class="sub-title">SIMUL 공개 데이터 재생</h3>
            <p class="fine-print">${HY.icon("info", 13)}IMU 전용 공개 데이터를 실시간처럼 재생해요. 압력·걸음 수는 미측정으로 표시되고 실제 아두이노 실측이 아니에요.</p>
          </div>
          <span class="badge badge-demo">공개 데이터 재생</span>
        </div>
        <div class="replay-form">
          <label><span>대상자</span><select class="input" data-replay-field="participant"><option value="A">참여자 A</option><option value="B">참여자 B</option><option value="C">참여자 C</option></select></label>
          <label><span>SIMUL 참여자</span><select class="input" data-replay-field="sim"><option value="">불러오는 중…</option></select></label>
          <label class="wide"><span>파일</span><select class="input" data-replay-field="file"><option value="">파일 선택</option></select></label>
          <label><span>재생 속도</span><select class="input" data-replay-field="speed"><option value="1">1×</option><option value="2">2×</option><option value="4" selected>4×</option><option value="0.5">0.5×</option></select></label>
        </div>
        <div class="replay-actions">
          <button type="button" class="btn btn-primary" id="replay-start" data-replay-action="start">${HY.icon("play", 16)}재생 시작</button>
          <button type="button" class="btn btn-ghost" data-replay-action="pause">${HY.icon("pause", 16)}일시정지</button>
          <button type="button" class="btn btn-ghost" data-replay-action="resume">${HY.icon("play", 16)}재개</button>
          <button type="button" class="btn btn-ghost" data-replay-action="stop">${HY.icon("stop", 16)}종료</button>
        </div>
        <div class="replay-status" data-replay-status></div>
      </div>`;
  };

  /* ------------------------------------------------------------------ boot */
  async function boot() {
    window.addEventListener("hashchange", navigate);
    try {
      const me = await HY.api("/api/me", { skipAuthRedirect: true });
      HY.state.account = me.account;
    } catch (e) {
      HY.state.account = null;
    }
    if (!HY.state.account) {
      if (location.hash !== "#/login") history.replaceState(null, "", "#/login");
      await mountView("login", { name: "login", params: {} });
      return;
    }
    const role = HY.state.account.role;
    const expected = role === "social_worker" ? "worker" : role;
    const parsed = parseHash();
    if (parsed.name !== expected) history.replaceState(null, "", roleHome(role));
    await navigate();
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", boot);
  } else {
    boot();
  }
})();
