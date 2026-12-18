/* 효자신 — 담당 복지사 화면 (PC 우선 업무용 대시보드 + 시연 관리) */
(function () {
  "use strict";
  const HY = window.HY;
  const esc = HY.esc;
  const icon = HY.icon;

  const SOURCE_OPTIONS = [
    { value: "virtual_demo_30d", label: "가상 일별 데이터" },
    { value: "sensor_simulator", label: "센서 시뮬레이터" },
    { value: "arduino_realtime", label: "실제 슬리퍼" },
    { value: "simul_public_replay", label: "SIMUL 공개 데이터 재생" },
  ];

  const REPLAY_STATE_LABELS = { idle: "대기", running: "재생 중", paused: "일시정지", stopped: "종료됨", finished: "재생 완료", error: "오류" };

  /* ------------------------------------------------------------- helpers */
  function unmeasured() {
    return '<span class="unmeasured">미측정</span>';
  }

  function mergedToday(entry, rtEntry) {
    return Object.assign({}, (entry && entry.today) || {}, (rtEntry && rtEntry.daily && rtEntry.daily.today) || {});
  }

  function caseOf(entry, rtEntry) {
    return (rtEntry && rtEntry.daily && rtEntry.daily.case !== undefined ? rtEntry.daily.case : entry.case) || null;
  }

  function guardianRespOf(entry, rtEntry) {
    return (rtEntry && rtEntry.daily && rtEntry.daily.guardian_response !== undefined ? rtEntry.daily.guardian_response : entry.guardian_response) || null;
  }

  function statusPillText(today) {
    if (!today) return { text: "확인 중", tone: "muted" };
    if (today.collection_state === "missing" || today.collection_state === "insufficient") return { text: "기록 없음", tone: "warn" };
    if (today.device_check) return { text: "기기 확인", tone: "warn" };
    if (today.activity_signal) return { text: "확인 필요", tone: "bad" };
    if (today.activity_status === "평소 범위") return { text: "평소 범위", tone: "ok" };
    if (today.activity_status === "하락 관찰") return { text: "활동 감소", tone: "warn" };
    if (today.activity_status === "형성 중") return { text: "관찰 중", tone: "info" };
    return { text: today.activity_status || "확인 중", tone: "muted" };
  }

  function declineLabel(today) {
    if (!today) return { text: "확인 중", tone: "muted" };
    const rules = today.signal_rules || [];
    if (rules.includes("rapid_drop") && rules.includes("cumulative_decline")) return { text: "급격한 감소 · 점진적 감소", tone: "bad" };
    if (rules.includes("rapid_drop")) return { text: "급격한 감소", tone: "bad" };
    if (rules.includes("cumulative_decline")) return { text: "점진적 감소", tone: "warn" };
    if (today.collection_state === "missing" || today.collection_state === "insufficient") return { text: "기록 없음", tone: "warn" };
    if (today.device_check) return { text: "기기 확인", tone: "warn" };
    if (today.activity_status === "하락 관찰") return { text: "활동 감소 관찰", tone: "warn" };
    if (today.activity_status === "평소 범위") return { text: "평소 범위", tone: "ok" };
    return { text: today.activity_status || "관찰 중", tone: "info" };
  }

  function fmtRate(v) {
    if (v === null || v === undefined || Number.isNaN(Number(v))) return "—";
    const n = Number(v);
    if (Math.abs(n) < 0.05) return "0%";
    return `${n > 0 ? "-" : "+"}${Math.abs(n).toFixed(Math.abs(n) % 1 < 0.05 ? 0 : 1)}%`;
  }

  function rateTone(v) {
    if (v === null || v === undefined) return "muted";
    const n = Number(v);
    if (n > 25) return "bad";
    if (n > 5) return "warn";
    return "ok";
  }

  function simHelpHTML() {
    return `
      <details class="tech-details">
        <summary>${icon("sliders", 16)}센서 시뮬레이터로 데이터 보내기</summary>
        <div class="tech-details-body">
          <p class="fine-print">${icon("info", 13)}가상 원시 센서 데이터를 실제 수신 경로로 보냅니다. 실제 스마트 슬리퍼도 같은 경로로 데이터를 보내요.</p>
          <pre class="code-block">WALKCARE_DEVICE_TOKEN=&lt;기기 토큰&gt; .venv/bin/python simulator.py \\
  --base-url http://&lt;서버 주소&gt; --token &lt;기기 토큰&gt; \\
  --participant B --scenario normal --seconds 30</pre>
          <div class="scenario-list">
            ${[
              ["normal", "보통 걷기"],
              ["slow", "느린 걷기"],
              ["still", "서 있기"],
              ["seated", "앉아 있기"],
              ["one_side_missing", "한쪽 누락"],
              ["transmission_stop", "전송 중단"],
              ["recovery", "중단 후 복구"],
              ["left_right_diff", "좌우 차이"],
            ]
              .map(([key, label]) => `<span class="scenario-chip"><code>${key}</code>${esc(label)}</span>`)
              .join("")}
          </div>
        </div>
      </details>`;
  }

  /* -------------------------------------------------- foot pressure SVG */
  function pressureColor(p) {
    if (p === null || p === undefined || Number.isNaN(Number(p))) return "#DCEBEE";
    const v = Math.max(0, Math.min(1, Number(p)));
    if (v <= 0.02) return "#DCEBEE";
    if (v < 0.35) return "#8FD9CF";
    if (v < 0.65) return "#0E9F8E";
    if (v < 0.85) return "#F08A24";
    return "#E5484D";
  }

  function footSvg(side, heel, ball, available) {
    const isLeft = side === "left";
    const hp = available && heel !== null && heel !== undefined ? Math.max(0, Math.min(1, Number(heel))) : 0;
    const bp = available && ball !== null && ball !== undefined ? Math.max(0, Math.min(1, Number(ball))) : 0;
    const hColor = available ? pressureColor(hp) : "#DCEBEE";
    const bColor = available ? pressureColor(bp) : "#DCEBEE";
    const hR = 13 + hp * 5;
    const bR = 13 + bp * 5;
    const inner = `
      <path class="foot-outline" d="M64 12C46 12 36 24 37 42C38 56 48 66 54 82C60 98 60 114 57 132C54 150 44 166 44 194C44 228 54 270 68 270C82 270 92 228 92 194C92 166 82 150 79 132C76 114 76 98 84 82C92 68 102 56 101 40C100 22 86 12 64 12Z"/>
      <path class="foot-arch" d="M60 150C66 170 66 190 62 212"/>
      <circle cx="68" cy="228" r="${(hR + 7).toFixed(1)}" fill="${hColor}" opacity="${(available ? 0.18 + hp * 0.2 : 0.08).toFixed(2)}"/>
      <circle cx="68" cy="228" r="${hR.toFixed(1)}" fill="${hColor}" stroke="#fff" stroke-width="2.5" class="${available && hp > 0.05 ? "sensor-active" : ""}"/>
      <circle cx="84" cy="104" r="${(bR + 7).toFixed(1)}" fill="${bColor}" opacity="${(available ? 0.18 + bp * 0.2 : 0.08).toFixed(2)}"/>
      <circle cx="84" cy="104" r="${bR.toFixed(1)}" fill="${bColor}" stroke="#fff" stroke-width="2.5" class="${available && bp > 0.05 ? "sensor-active" : ""}"/>`;
    const body = isLeft ? inner : `<g transform="translate(140,0) scale(-1,1)">${inner}</g>`;
    const hx = isLeft ? 68 : 72;
    const bx = isLeft ? 84 : 56;
    return `
      <div class="foot-wrap">
        <span class="foot-label">${isLeft ? "왼발" : "오른발"}</span>
        <svg class="foot-svg" viewBox="0 0 140 288" role="img" aria-label="${isLeft ? "왼발" : "오른발"} 슬리퍼 압력 센서">
          ${body}
          <text x="${hx}" y="256" text-anchor="middle" class="foot-tag">뒤꿈치</text>
          <text x="${bx}" y="132" text-anchor="middle" class="foot-tag">발볼</text>
        </svg>
      </div>`;
  }

  /* 현재 값이 0이면 최근 1.2초 시계열에서 가장 최근의 실제 접촉 값을 사용한다(임의 생성 아님). */
  function recentPressure(rt) {
    const p = rt.pressure || {};
    const pick = (side, part) => {
      const series = (p[side] && p[side].series) || [];
      for (let i = series.length - 1; i >= 0; i--) {
        const v = series[i][part];
        if (v !== null && v !== undefined && Number(v) > 0.02) return Number(v);
      }
      const cur = p[side] ? p[side][part] : null;
      return cur !== null && cur !== undefined ? Number(cur) : 0;
    };
    return {
      left: { heel: pick("left", "heel"), ball: pick("left", "ball") },
      right: { heel: pick("right", "heel"), ball: pick("right", "ball") },
    };
  }

  function footPressureHTML(rt) {
    if (!rt) {
      return `<div class="feet-empty">${HY.emptyState("footsteps", "센서 데이터를 기다리고 있어요", "아래에서 공개 데이터 재생을 시작하거나 시뮬레이터를 실행하면 발바닥 압력이 표시돼요.")}</div>`;
    }
    const available = rt.pressure_available !== false;
    const p = available ? recentPressure(rt) : {};
    const left = p.left || {};
    const right = p.right || {};
    const replay = rt.source === "simul_public_replay";
    return `
      <div class="feet-stage ${available ? "" : "unavailable"}">
        ${footSvg("left", left.heel, left.ball, available)}
        ${footSvg("right", right.heel, right.ball, available)}
        ${
          available
            ? ""
            : `<div class="feet-overlay">${icon("info", 18)}<strong>${replay ? "압력 측정 불가" : "압력 정보 없음"}</strong><span>${replay ? "IMU 전용 공개 데이터라 압력을 측정할 수 없어요" : "이 데이터에는 압력센서가 없어요"}</span></div>`
        }
      </div>
      <div class="feet-legend">
        <span><i style="background:#DCEBEE"></i>접촉 없음</span>
        <span><i style="background:#0E9F8E"></i>보통</span>
        <span><i style="background:#F08A24"></i>높음</span>
        <span><i style="background:#E5484D"></i>매우 높음</span>
        <em>${available ? "실제 부착된 뒤꿈치·발볼 센서 4곳 · 최근 측정값 기준" : "측정하지 않은 부위는 표시하지 않아요"}</em>
      </div>`;
  }

  /* ================================================================ view */
  HY.views.worker = {
    async mount(root, route) {
      const account = HY.state.account;
      let dashboard = null;
      let rtData = HY.state.rt && HY.state.rt.role === "social_worker" ? HY.state.rt : null;
      let destroyed = false;
      let currentPage = null;
      let currentKey = "";
      let detail = null;
      let detailPid = null;
      let detailView = "summary";
      let detailSource = "virtual_demo_30d";
      let detailReplay = null;
      let caseState = null;
      let trendsWindow = 7;
      let todayFilter = "all";
      let todaySearch = "";
      let activeReplay = null;
      let replayPagePid = "B";
      let fallPid = "A";
      let fallDetail = null;
      let fallFetching = false;
      let fallLastKey = null;
      let dashboardRefreshing = false;
      let caseRefreshing = false;
      let notifOpen = false;

      root.innerHTML = `
        <div class="worker-shell">
          <aside class="sidebar">
            <div class="sidebar-brand">
              <span class="logo-mark sm">${icon("logo", 22)}</span>
              <div class="sidebar-brand-text"><strong>효자신</strong><span>복지사 업무</span></div>
            </div>
            <nav class="side-nav" aria-label="복지사 메뉴">
              <p class="side-label">업무</p>
              <button type="button" class="side-link" data-nav="today">${icon("home", 19)}<span>오늘</span></button>
              <button type="button" class="side-link" data-nav="trends">${icon("trend", 19)}<span>보행 추이</span></button>
              <button type="button" class="side-link" data-nav="cases">${icon("folder", 19)}<span>케이스</span><span class="nav-count" id="nav-case-count" hidden></span></button>
              <p class="side-label">시연 관리</p>
              <button type="button" class="side-link" data-nav="realtime">${icon("radio", 19)}<span>실시간 AI 분석</span></button>
              <button type="button" class="side-link" data-nav="fall">${icon("siren", 19)}<span>가상 낙상 시연</span></button>
            </nav>
            <div class="sidebar-foot">
              <div class="side-account">
                <span class="avatar avatar-social_worker">복</span>
                <div><strong>${esc(account.display_name)}</strong><span>${esc(account.title || "담당 복지사")}</span></div>
              </div>
              <button type="button" class="icon-btn ghost" data-action="logout" aria-label="로그아웃">${icon("logout", 18)}</button>
            </div>
          </aside>
          <div class="worker-body">
            <header class="worker-topbar">
              <div class="topbar-title"><h1 id="worker-title">오늘</h1><p id="worker-sub"></p></div>
              <div class="topbar-right">
                <span id="live-indicator" class="live-indicator ok"><i class="live-dot"></i><span>실시간 연결</span></span>
                <span class="badge badge-demo">가상 시연 · 30일차 마감</span>
                <div class="notif-wrap">
                  <button type="button" class="icon-btn" id="notif-btn" aria-label="알림" aria-expanded="false">${icon("bell", 19)}<span class="notif-count" id="notif-count" hidden></span></button>
                  <div class="notif-panel" id="notif-panel" hidden></div>
                </div>
              </div>
            </header>
            <main id="worker-main" class="worker-main"></main>
          </div>
        </div>`;

      const main = root.querySelector("#worker-main");
      const titleEl = root.querySelector("#worker-title");
      const subEl = root.querySelector("#worker-sub");
      const notifBtn = root.querySelector("#notif-btn");
      const notifPanel = root.querySelector("#notif-panel");

      root.querySelector('[data-action="logout"]').addEventListener("click", () => HY.logout());
      HY.qsa("[data-nav]", root).forEach((btn) => {
        btn.addEventListener("click", () => {
          const nav = btn.dataset.nav;
          if (nav === "today") HY.go("#/worker");
          else if (nav === "trends") HY.go("#/worker/trends");
          else if (nav === "cases") HY.go("#/worker/cases");
          else if (nav === "realtime") HY.go("#/worker/realtime");
          else if (nav === "fall") HY.go("#/worker/fall");
        });
      });
      notifBtn.addEventListener("click", (ev) => {
        ev.stopPropagation();
        notifOpen = !notifOpen;
        renderNotifPanel();
      });
      document.addEventListener("click", (ev) => {
        if (notifOpen && !ev.target.closest(".notif-wrap")) {
          notifOpen = false;
          renderNotifPanel();
        }
      });

      function renderNotifPanel() {
        if (!notifPanel) return;
        notifPanel.hidden = !notifOpen;
        notifBtn.setAttribute("aria-expanded", notifOpen ? "true" : "false");
        if (!notifOpen) return;
        const notes = (dashboard && dashboard.notifications) || [];
        notifPanel.innerHTML = notes.length
          ? `<div class="notif-panel-head">최근 알림</div><ul class="notif-list">${notes
              .slice(0, 8)
              .map((n) => `<li><span class="notif-dot"></span><div><p>${esc(n.message)}</p><span>${esc(HY.fmtShortDateTime(n.created_at))}${n.read_at ? "" : " · 새 알림"}</span></div></li>`)
              .join("")}</ul>`
          : `<div class="notif-panel-head">최근 알림</div><p class="notif-empty">새 알림이 없어요.</p>`;
      }

      function updateNotifBadge() {
        const notes = (dashboard && dashboard.notifications) || [];
        const unread = notes.filter((n) => !n.read_at).length;
        const badge = root.querySelector("#notif-count");
        if (badge) {
          badge.hidden = unread === 0;
          badge.textContent = unread > 9 ? "9+" : String(unread);
        }
        const caseCount = ((dashboard && dashboard.participants) || []).filter((p) => p.case && p.case.is_open).length;
        const navCount = root.querySelector("#nav-case-count");
        if (navCount) {
          navCount.hidden = caseCount === 0;
          navCount.textContent = String(caseCount);
        }
        if (notifOpen) renderNotifPanel();
      }

      function setActiveNav(page) {
        const navKey = page === "case" || page === "participant" ? (page === "case" ? "cases" : "today") : page;
        HY.qsa("[data-nav]", root).forEach((b) => b.classList.toggle("active", b.dataset.nav === navKey));
      }

      function destroyReplays() {
        if (activeReplay) {
          activeReplay.destroy();
          activeReplay = null;
        }
        if (detailReplay) {
          detailReplay.destroy();
          detailReplay = null;
        }
      }

      function rtEntryOf(pid) {
        if (!rtData || !rtData.participants) return null;
        return rtData.participants.find((p) => p.participant_id === pid) || null;
      }

      async function ensureDashboard(force) {
        if (dashboard && !force) return dashboard;
        dashboard = await HY.api("/api/dashboard");
        updateNotifBadge();
        return dashboard;
      }

      function sortedParticipants() {
        const rtMap = {};
        ((rtData && rtData.participants) || []).forEach((p) => {
          rtMap[p.participant_id] = p;
        });
        const list = ((dashboard && dashboard.participants) || []).map((entry) => {
          const pid = entry.participant.id;
          const rtEntry = rtMap[pid] || null;
          return { entry, rtEntry, pid, prio: HY.priorityOf(entry, rtEntry) };
        });
        list.sort((a, b) => {
          if (a.prio.rank !== b.prio.rank) return a.prio.rank - b.prio.rank;
          const da = mergedToday(a.entry, a.rtEntry).decrease_rate_pct;
          const db = mergedToday(b.entry, b.rtEntry).decrease_rate_pct;
          const na = da === null || da === undefined ? -Infinity : Number(da);
          const nb = db === null || db === undefined ? -Infinity : Number(db);
          if (na !== nb) return nb - na;
          return a.pid.localeCompare(b.pid);
        });
        return list;
      }

      async function refreshDashboard(force) {
        if (dashboardRefreshing) return;
        dashboardRefreshing = true;
        try {
          await ensureDashboard(force);
          if (destroyed) return;
          if (currentPage === "today") renderToday();
          else if (currentPage === "trends") renderTrends();
          else if (currentPage === "cases") renderCases();
        } catch (err) {
          if (err.status !== 401) HY.toast(err.message, "error");
        } finally {
          dashboardRefreshing = false;
        }
      }

      /* ========================================================== TODAY */
      function todaySignature() {
        const list = sortedParticipants();
        return JSON.stringify(
          list.map(({ entry, rtEntry, prio }) => {
            const today = mergedToday(entry, rtEntry);
            const c = caseOf(entry, rtEntry);
            const g = guardianRespOf(entry, rtEntry);
            const rt = rtEntry ? rtEntry.realtime : null;
            const fall = rtEntry ? rtEntry.fall_event : null;
            return [entry.participant.id, prio.rank, prio.why, today.steps, today.activity_status, today.activity_signal, today.device_check, c ? c.status : null, g ? g.response_type : null, rt ? `${rt.display && rt.display.label}|${rt.connection_status}` : null, fall ? `${fall.event_id}|${fall.status}` : null];
          })
        );
      }

      function renderToday() {
        if (!dashboard) return;
        const list = sortedParticipants();
        const needCount = list.filter((x) => x.prio.rank <= 1).length;
        const waitingCount = list.filter((x) => {
          const c = caseOf(x.entry, x.rtEntry);
          return c && c.status === "guardian_pending";
        }).length;
        const missingCount = list.filter((x) => {
          const t = mergedToday(x.entry, x.rtEntry);
          return t.collection_state === "missing" || t.collection_state === "insufficient" || t.device_check;
        }).length;
        const activeFall = list.find((x) => x.rtEntry && x.rtEntry.fall_event && x.rtEntry.fall_event.is_active && x.rtEntry.fall_event.status !== "completed" && x.rtEntry.fall_event.status !== "elder_ok");

        const q = todaySearch.trim().toLowerCase();
        const filtered = list.filter(({ entry, rtEntry, prio, pid }) => {
          const today = mergedToday(entry, rtEntry);
          const c = caseOf(entry, rtEntry);
          if (q) {
            const hay = `${entry.participant.display_name} ${pid}`.toLowerCase();
            if (!hay.includes(q)) return false;
          }
          if (todayFilter === "need") return prio.rank <= 1 || (c && ["guardian_responded", "social_worker_confirmed"].includes(c.status));
          if (todayFilter === "decline") return !!today.activity_signal;
          if (todayFilter === "device") return today.device_check || today.collection_state === "missing" || today.collection_state === "insufficient";
          return true;
        });

        const rows = filtered
          .map(({ entry, rtEntry, pid, prio }) => {
            const p = entry.participant;
            const today = mergedToday(entry, rtEntry);
            const c = caseOf(entry, rtEntry);
            const g = guardianRespOf(entry, rtEntry);
            const rt = rtEntry ? rtEntry.realtime : null;
            const sp = statusPillText(today);
            const hasSteps = today.steps !== null && today.steps !== undefined;
            const rate = today.decrease_rate_pct;
            const timeline = entry.timeline || [];
            const last7 = timeline.slice(-7);
            const rtLine = rt && rt.connection_status === "connected" && rt.display && ["walking", "standing"].includes(rt.display.state) ? `<span class="row-live"><i class="live-dot"></i>${esc(rt.display.label)}</span>` : "";
            return `
              <article class="person-row tone-${prio.tone}" data-pid="${esc(pid)}">
                <div class="person-main">
                  <span class="avatar avatar-elder">${esc(pid)}</span>
                  <div class="person-text">
                    <div class="person-name"><h3>${esc(p.display_name)}</h3>${HY.pill(sp.text, sp.tone)}${rtLine}</div>
                    <p class="person-reason">${esc(prio.why)}</p>
                  </div>
                </div>
                <div class="person-metric steps">
                  <span>오늘 걸음</span>
                  <strong>${hasSteps ? HY.fmtInt(today.steps) : "측정 안 됨"}</strong>
                  <em>${today.m !== null && today.m !== undefined ? `평소 ${HY.fmtInt(today.m)}` : "기준선 없음"}</em>
                </div>
                <div class="person-metric change">
                  <span>평소 대비</span>
                  <strong class="tone-${rateTone(rate)}">${hasSteps ? fmtRate(rate) : "—"}</strong>
                  <em>${hasSteps && rate !== null && rate !== undefined ? (Number(rate) > 0 ? "감소" : Number(rate) < 0 ? "증가" : "평소와 같음") : "기록 없음"}</em>
                </div>
                <div class="person-spark" title="최근 7일 활동 추이">
                  ${HY.charts.sparkline(last7, { baseline: today.m, width: 128, height: 40, label: `${p.display_name} 최근 7일 활동 추이` })}
                </div>
                <div class="person-actions">
                  ${c ? `<button type="button" class="btn btn-primary btn-sm" data-open-case="${esc(pid)}">케이스 열기</button>` : ""}
                  <button type="button" class="btn btn-ghost btn-sm" data-open-participant="${esc(pid)}">상세 보기</button>
                </div>
              </article>`;
          })
          .join("");

        const filters = [
          { key: "all", label: "전체", count: list.length },
          { key: "need", label: "확인 필요", count: list.filter((x) => x.prio.rank <= 1).length },
          { key: "decline", label: "활동량 감소", count: list.filter((x) => mergedToday(x.entry, x.rtEntry).activity_signal).length },
          { key: "device", label: "기기 확인", count: list.filter((x) => { const t = mergedToday(x.entry, x.rtEntry); return t.device_check || t.collection_state === "missing" || t.collection_state === "insufficient"; }).length },
        ];

        main.innerHTML = `
          <div class="today-page">
            ${activeFall ? `<button type="button" class="fall-strip" data-goto="fall">${icon("siren", 18)}<span><strong>가상 낙상 의심 시연 진행 중</strong> · ${esc(activeFall.entry.participant.display_name)} · ${esc(activeFall.rtEntry.fall_event.status_label || "")}</span>${icon("chevronRight", 16)}</button>` : ""}
            <div class="kpi-row">
              <button type="button" class="kpi kpi-need ${todayFilter === "need" ? "active" : ""}" data-kpi-filter="need">
                <span class="kpi-ico">${icon("alert", 22)}</span>
                <span class="kpi-text"><span>확인 필요</span><strong>${needCount}<small>명</small></strong></span>
              </button>
              <button type="button" class="kpi kpi-wait" data-kpi-filter="all">
                <span class="kpi-ico">${icon("clock", 22)}</span>
                <span class="kpi-text"><span>답변 기다리는 중</span><strong>${waitingCount}<small>명</small></strong></span>
              </button>
              <button type="button" class="kpi kpi-miss ${todayFilter === "device" ? "active" : ""}" data-kpi-filter="device">
                <span class="kpi-ico">${icon("wifiOff", 22)}</span>
                <span class="kpi-text"><span>수집 끊김</span><strong>${missingCount}<small>명</small></strong></span>
              </button>
            </div>
            <div class="toolbar">
              <div class="search-box">${icon("search", 18)}<input id="today-search" type="search" placeholder="이름으로 검색" value="${HY.attr(todaySearch)}" aria-label="대상자 검색" /></div>
              <div class="filter-chips" role="tablist" aria-label="대상자 필터">
                ${filters.map((f) => `<button type="button" class="filter-chip ${todayFilter === f.key ? "active" : ""}" data-filter="${f.key}">${esc(f.label)}<span>${f.count}</span></button>`).join("")}
              </div>
            </div>
            <div class="person-list" id="person-list">
              ${rows || HY.emptyState("search", "조건에 맞는 대상자가 없어요", "검색어나 필터를 바꿔 보세요.")}
            </div>
          </div>`;

        const searchInput = main.querySelector("#today-search");
        if (searchInput) {
          searchInput.addEventListener("input", () => {
            todaySearch = searchInput.value;
            const pos = searchInput.selectionStart;
            renderToday();
            const el = main.querySelector("#today-search");
            if (el) {
              el.focus();
              try { el.setSelectionRange(pos, pos); } catch (e) { /* ignore */ }
            }
          });
        }
        HY.qsa("[data-filter], [data-kpi-filter]", main).forEach((btn) => {
          btn.addEventListener("click", () => {
            todayFilter = btn.dataset.filter || btn.dataset.kpiFilter;
            renderToday();
          });
        });
        HY.qsa("[data-open-participant]", main).forEach((btn) => {
          btn.addEventListener("click", () => HY.go(`#/worker/participant/${encodeURIComponent(btn.dataset.openParticipant)}`));
        });
        HY.qsa("[data-open-case]", main).forEach((btn) => {
          btn.addEventListener("click", () => HY.go(`#/worker/cases/${encodeURIComponent(btn.dataset.openCase)}`));
        });
        HY.qsa("[data-goto]", main).forEach((btn) => {
          btn.addEventListener("click", () => HY.go("#/worker/fall"));
        });
      }

      async function showToday() {
        currentPage = "today";
        currentKey = "today";
        detail = null;
        caseState = null;
        destroyReplays();
        setActiveNav("today");
        titleEl.textContent = "오늘";
        subEl.textContent = "먼저 연락할 어르신과 오늘의 변화를 확인하세요.";
        if (!dashboard) main.innerHTML = `<div class="loading-block"><span class="spinner"></span>불러오고 있어요…</div>`;
        try {
          await ensureDashboard(true);
        } catch (err) {
          main.innerHTML = `<div class="panel">${HY.emptyState("alert", "현황을 불러오지 못했어요", esc(err.message))}</div>`;
          return;
        }
        if (destroyed) return;
        renderToday();
      }

      /* ========================================================= TRENDS */
      function renderTrends() {
        if (!dashboard) return;
        const list = sortedParticipants();
        const cards = list
          .map(({ entry, rtEntry, pid }) => {
            const p = entry.participant;
            const today = mergedToday(entry, rtEntry);
            const timeline = entry.timeline || [];
            const days = timeline.slice(-trendsWindow);
            const dl = declineLabel(today);
            const hasSteps = today.steps !== null && today.steps !== undefined;
            const signalDays = days.filter((d) => d.activity_signal);
            const missingDays = days.filter((d) => d.steps === null || d.steps === undefined);
            const signalText = signalDays.length ? `활동 감소 신호 ${signalDays.map((d) => HY.charts.shortDate(d.date)).join(", ")}` : trendsWindow === 7 ? "최근 7일 신호 없음" : "최근 28일 신호 없음";
            const missingText = missingDays.length ? `기록 없음 ${missingDays.length}일` : "빠진 기록 없음";
            return `
              <article class="trend-card-lg">
                <div class="trend-card-head">
                  <div class="trend-person"><span class="avatar avatar-elder">${esc(pid)}</span><div><h3>${esc(p.display_name)}</h3><span>${esc(signalText)}</span></div></div>
                  ${HY.pill(dl.text, dl.tone)}
                </div>
                <div class="trend-stats">
                  <div><span>평소 걸음</span><strong>${today.m !== null && today.m !== undefined ? HY.fmtInt(today.m) : "—"}</strong></div>
                  <div><span>${trendsWindow === 7 ? "최근 7일" : "최근 28일"} 마지막</span><strong>${hasSteps ? HY.fmtInt(today.steps) : "기록 없음"}</strong></div>
                  <div><span>평소 대비</span><strong class="tone-${rateTone(today.decrease_rate_pct)}">${hasSteps ? fmtRate(today.decrease_rate_pct) : "—"}</strong></div>
                </div>
                <div class="trend-chart-wrap">
                  ${HY.charts.trendChart({ days, height: 230, width: 440, baseline: today.m, label: `${p.display_name} 최근 ${trendsWindow}일 활동량 추이` })}
                </div>
                <div class="trend-card-foot">
                  <span class="trend-note">${icon("info", 13)}${esc(missingText)}</span>
                  <button type="button" class="btn btn-ghost btn-sm" data-open-participant="${esc(pid)}">상세 분석 ${icon("arrowRight", 15)}</button>
                </div>
              </article>`;
          })
          .join("");

        main.innerHTML = `
          <div class="trends-page">
            <div class="page-toolbar">
              <div class="segmented" role="tablist" aria-label="기간 선택">
                <button type="button" class="seg-btn ${trendsWindow === 7 ? "active" : ""}" data-window="7">최근 7일</button>
                <button type="button" class="seg-btn ${trendsWindow === 28 ? "active" : ""}" data-window="28">최근 28일</button>
              </div>
              <div class="chart-legend inline">
                <span class="legend-item"><i style="background:#0E9F8E"></i>걸음 수</span>
                <span class="legend-item"><i class="dash"></i>평소 걸음</span>
                <span class="legend-item"><i style="background:#E5484D"></i>활동 감소 신호</span>
                <span class="legend-item"><i class="hatch"></i>기록 없음</span>
              </div>
            </div>
            <div class="trend-grid-lg">${cards}</div>
          </div>`;

        HY.qsa("[data-window]", main).forEach((btn) => {
          btn.addEventListener("click", () => {
            trendsWindow = Number(btn.dataset.window);
            renderTrends();
          });
        });
        HY.qsa("[data-open-participant]", main).forEach((btn) => {
          btn.addEventListener("click", () => HY.go(`#/worker/participant/${encodeURIComponent(btn.dataset.openParticipant)}`));
        });
      }

      async function showTrends() {
        currentPage = "trends";
        currentKey = "trends";
        detail = null;
        caseState = null;
        destroyReplays();
        setActiveNav("trends");
        titleEl.textContent = "보행 추이";
        subEl.textContent = "전체 대상자의 활동 변화를 기간별로 비교해요.";
        try {
          await ensureDashboard(false);
        } catch (err) {
          main.innerHTML = `<div class="panel">${HY.emptyState("alert", "데이터를 불러오지 못했어요", esc(err.message))}</div>`;
          return;
        }
        if (destroyed) return;
        renderTrends();
      }

      /* ========================================================== CASES */
      function renderCases() {
        if (!dashboard) return;
        const list = sortedParticipants();
        const rows = list
          .map(({ entry, rtEntry, pid }) => {
            const p = entry.participant;
            const today = mergedToday(entry, rtEntry);
            const c = caseOf(entry, rtEntry);
            const g = guardianRespOf(entry, rtEntry);
            const statusLabel = c ? c.status_label || HY.CASE_STATUS_LABELS[c.status] || c.status : "케이스 없음";
            const reason = c ? HY.humanReason(today, c, g) : HY.humanReason(today, null, null);
            return `
              <article class="case-row ${c ? "" : "no-case"}">
                <div class="case-row-main">
                  <span class="avatar avatar-elder">${esc(pid)}</span>
                  <div class="case-row-text">
                    <div class="case-row-name"><h3>${esc(p.display_name)}</h3>${c ? HY.pill(statusLabel, HY.caseTone(c.status)) : HY.pill("케이스 없음", "muted")}</div>
                    <p>${esc(reason)}</p>
                  </div>
                </div>
                <div class="case-row-meta">
                  ${c ? `<span>${icon("calendar", 14)}${esc(HY.fmtDate(c.trigger_date))} 시작</span>` : `<span>${icon("checkCircle", 14)}확인이 필요한 건이 없어요</span>`}
                  ${g ? `<span>${icon("chat", 14)}보호자 · ${esc(g.response_label || HY.GUARDIAN_RESPONSE_LABELS[g.response_type] || g.response_type)}</span>` : c ? `<span>${icon("clock", 14)}보호자 응답 대기</span>` : ""}
                </div>
                <div class="case-row-actions">
                  ${c ? `<button type="button" class="btn btn-primary btn-sm" data-open-case="${esc(pid)}">케이스 열기 ${icon("arrowRight", 15)}</button>` : `<button type="button" class="btn btn-ghost btn-sm" data-open-participant="${esc(pid)}">상세 보기</button>`}
                </div>
              </article>`;
          })
          .join("");
        main.innerHTML = `<div class="cases-page"><div class="case-list">${rows}</div></div>`;
        HY.qsa("[data-open-case]", main).forEach((btn) => btn.addEventListener("click", () => HY.go(`#/worker/cases/${encodeURIComponent(btn.dataset.openCase)}`)));
        HY.qsa("[data-open-participant]", main).forEach((btn) => btn.addEventListener("click", () => HY.go(`#/worker/participant/${encodeURIComponent(btn.dataset.openParticipant)}`)));
      }

      async function showCases() {
        currentPage = "cases";
        currentKey = "cases";
        detail = null;
        caseState = null;
        destroyReplays();
        setActiveNav("cases");
        titleEl.textContent = "케이스";
        subEl.textContent = "보호자 응답 확인부터 상담·재연락까지 이어서 처리하세요.";
        try {
          await ensureDashboard(false);
        } catch (err) {
          main.innerHTML = `<div class="panel">${HY.emptyState("alert", "케이스를 불러오지 못했어요", esc(err.message))}</div>`;
          return;
        }
        if (destroyed) return;
        renderCases();
      }

      /* ==================================================== CASE WORKSPACE */
      async function loadCase(pid) {
        const dash = await ensureDashboard(false);
        const entry = dash.participants.find((p) => p.participant.id === pid);
        if (!entry) {
          const err = new Error("대상자를 찾을 수 없어요.");
          err.code = "not_found";
          throw err;
        }
        let cd = null;
        if (entry.case) cd = await HY.api(`/api/cases/${encodeURIComponent(entry.case.id)}`);
        return { pid, entry, cd, welfare: { result: null, selected: new Set(), loading: false, error: null, query: { region: "서울 중구", keyword: "식사 지원", scenario: "normal", dataset: "auto" }, expanded: new Set() } };
      }

      function caseDraftDirty() {
        if (!caseState || !caseState.cd) return false;
        const consult = caseState.cd.consultation;
        const textEl = main.querySelector("#case-consult-text");
        const desiredEl = main.querySelector("#case-desired");
        const usageEl = main.querySelector("#case-usage");
        const recontactEl = main.querySelector("#case-recontact-date");
        if (!textEl) return false;
        const savedText = (consult && consult.consultation_text) || "";
        const savedDesired = (consult && consult.desired_support) || "";
        const savedUsage = (consult && consult.service_usage_status) || "unknown";
        const savedRecontact = (consult && consult.recontact_date) || "";
        return textEl.value.trim() !== savedText.trim() || desiredEl.value.trim() !== savedDesired.trim() || usageEl.value !== savedUsage || (recontactEl && recontactEl.value !== savedRecontact);
      }

      function renderAttachedList(list) {
        if (!list || !list.length) return `<p class="muted-text">아직 연결된 복지서비스 근거가 없어요.</p>`;
        return `<ul class="attached-list">${list
          .map((w) => `<li><span class="attached-ico">${icon("link", 15)}</span><div><strong>${esc((w.snapshot && w.snapshot.title) || w.evidence_key)}</strong><span>${esc(w.evidence_key)} · ${esc(HY.fmtShortDateTime(w.attached_at))}</span></div></li>`)
          .join("")}</ul>`;
      }

      function renderCase() {
        if (!caseState) return;
        const { pid, entry, cd } = caseState;
        const p = entry.participant;
        const today = mergedToday(entry, rtEntryOf(pid));
        if (!cd) {
          main.innerHTML = `
            <div class="case-page">
              <button type="button" class="back-link" id="case-back">${icon("arrowLeft", 16)}케이스 목록</button>
              <div class="panel">${HY.emptyState("folder", "열린 케이스가 없어요", `${esc(p.display_name)}님은 지금 확인이 필요한 건이 없어요.`)}<div class="empty-actions"><button type="button" class="btn btn-ghost" id="case-to-detail">${icon("user", 16)}대상자 상세 보기</button></div></div>
            </div>`;
          main.querySelector("#case-back").addEventListener("click", () => HY.go("#/worker/cases"));
          main.querySelector("#case-to-detail").addEventListener("click", () => HY.go(`#/worker/participant/${encodeURIComponent(pid)}`));
          return;
        }
        const c = cd.case || {};
        const allowed = cd.allowed_actions || [];
        const consult = cd.consultation;
        const gResp = cd.guardian_response;
        const gResponses = cd.guardian_responses || [];
        const evidence = cd.evidence || [];
        const transitions = cd.transitions || [];
        const welfareEvidence = cd.welfare_evidence || [];
        const canConfirm = allowed.includes("confirm_guardian_response");
        const canSave = allowed.includes("save_consultation") || allowed.includes("edit_consultation");
        const canRecontact = allowed.includes("plan_recontact");
        const steps = HY.caseStepStates(c, transitions, gResponses);
        const guardianSkipped = steps.some((s) => s.key === "guardian" && s.state === "skipped");
        const handoff = transitions.find((t) => typeof t.event === "string" && t.event.indexOf("handoff:") === 0);
        const handoffType = handoff && handoff.detail ? handoff.detail.event_type : null;
        const handoffMsg = handoff && handoff.detail ? handoff.detail.message : "";
        const elderHelpMsg = handoffType === "elder_help_request" ? handoffMsg || "도움이 필요해요" : null;
        const headline = HY.humanReason(today, c, gResp);
        const usage = consult ? consult.service_usage_status : "unknown";
        const recontactSaved = (consult && consult.recontact_date) || "";
        const signalChips = [];
        (today.signal_rules || []).forEach((r) => signalChips.push(`<span class="chip chip-red">${esc(HY.ruleLabel(r))}</span>`));
        if (today.device_check || today.collection_state === "missing") signalChips.push(`<span class="chip chip-orange">기기 결측 ${today.missing_streak || ""}일</span>`);
        const simEvents = [
          { key: "guardian_unavailable", allowedKey: "simulate_guardian_unavailable", label: "보호자 부재", desc: "보호자에게 연락이 닿지 않는 상황으로 가정해 복지사에게 인계해요." },
          { key: "sharing_expired", allowedKey: "simulate_sharing_events", label: "공유 만료", desc: "보호자 공유를 만료 처리하고 복지사에게 인계해요." },
          { key: "sharing_revoked", allowedKey: "simulate_sharing_events", label: "공유 철회", desc: "보호자 공유를 철회 처리하고 복지사에게 인계해요." },
          { key: "virtual_high_risk", allowedKey: "simulate_virtual_high_risk", label: "가상 고위험 조건", desc: "별도 가상 고위험 조건을 가정해 복지사 확인 단계로 진행해요." },
        ].filter((e) => allowed.includes(e.allowedKey));

        main.innerHTML = `
          <div class="case-page">
            <button type="button" class="back-link" id="case-back">${icon("arrowLeft", 16)}케이스 목록</button>
            <div class="case-top">
              <div class="case-top-person">
                <span class="avatar avatar-elder lg">${esc(pid)}</span>
                <div>
                  <h2>${esc(p.display_name)} <span class="pid">${esc(pid)}</span></h2>
                  <p>${esc(c.cause_label || "확인")} · ${esc(HY.fmtDateFull(c.trigger_date))} 시작</p>
                </div>
              </div>
              <div class="case-top-actions">
                ${HY.pill(c.status_label || HY.CASE_STATUS_LABELS[c.status] || c.status, HY.caseTone(c.status), "shield")}
                <button type="button" class="btn btn-ghost btn-sm" id="case-to-detail">${icon("user", 15)}대상자 상세</button>
              </div>
            </div>
            <div class="case-stepper-card">${HY.stepsHTML(steps, "steps-wide")}</div>
            <div id="case-stale-banner" class="stale-banner" hidden>${icon("info", 15)}<span>상태가 바뀌었어요. 작성 중인 내용을 저장한 뒤 새로고침해 주세요.</span><button type="button" class="btn btn-ghost btn-sm" id="case-stale-refresh">새로고침</button></div>
            <div class="case-flow">
              <section class="flow-step" data-step="1">
                <div class="flow-head"><span class="flow-num">1</span><div><h3>왜 연락해야 하는지</h3><p>${esc(headline)}</p></div></div>
                <div class="flow-body">
                  ${elderHelpMsg ? `<div class="callout callout-orange">${icon("chat", 18)}<div><strong>어르신이 “${esc(elderHelpMsg)}”라고 도움을 요청했어요.</strong><p>보호자 확인 없이 바로 전달된 건이에요.</p></div></div>` : ""}
                  <div class="mini-summary">
                    <div><span>오늘 걸음</span><strong>${today.steps !== null && today.steps !== undefined ? `${HY.fmtInt(today.steps)}걸음` : "측정 안 됨"}</strong></div>
                    <div><span>평소 걸음</span><strong>${today.m !== null && today.m !== undefined ? `${HY.fmtInt(today.m)}걸음` : "—"}</strong></div>
                    <div><span>평소 대비</span><strong class="tone-${rateTone(today.decrease_rate_pct)}">${today.steps !== null && today.steps !== undefined ? fmtRate(today.decrease_rate_pct) : "—"}</strong></div>
                    <div><span>관측 상태</span><strong>${esc(today.observation_quality || "—")}</strong></div>
                  </div>
                  ${signalChips.length ? `<div class="chip-row">${signalChips.join("")}</div>` : ""}
                  ${
                    evidence.length
                      ? `<ul class="evidence-list">${evidence
                          .filter((e) => e.active)
                          .map((e) => `<li><strong>${esc(e.rule === "rapid_drop" ? "급격한 감소" : e.rule === "cumulative_decline" ? "점진적 감소" : e.rule === "device_missing" ? "기기 결측" : e.rule)}</strong><span>${esc(e.observation_date)}</span></li>`)
                          .join("")}</ul>`
                      : ""
                  }
                </div>
              </section>

              <section class="flow-step" data-step="2">
                <div class="flow-head"><span class="flow-num">2</span><div><h3>보호자 응답 확인</h3><p>${gResp ? "보호자님의 응답을 확인했어요." : guardianSkipped ? "보호자 확인 없이 전달된 건이에요." : "보호자님의 응답을 기다리고 있어요."}</p></div></div>
                <div class="flow-body">
                  ${
                    gResp
                      ? `<div class="guardian-response-box">
                          <div class="gr-head"><strong>${esc(gResp.response_label || HY.GUARDIAN_RESPONSE_LABELS[gResp.response_type] || gResp.response_type)}</strong><span>${esc(HY.fmtShortDateTime(gResp.created_at))}</span></div>
                          ${gResp.message ? `<p>“${esc(gResp.message)}”</p>` : `<p class="muted-text">별도 메모는 없어요.</p>`}
                        </div>`
                      : `<div class="waiting-box">${icon("clock", 18)}<span>${guardianSkipped ? "어르신 도움 요청으로 보호자 확인 단계가 생략됐어요." : "보호자 응답이 도착하면 이곳에 표시돼요."}</span></div>`
                  }
                  ${canConfirm ? `<button type="button" class="btn btn-primary" id="case-confirm">${icon("checkCircle", 17)}보호자 응답 확인</button>` : ""}
                  ${!gResp && !guardianSkipped && c.status === "guardian_pending" ? `<p class="fine-print">${icon("info", 13)}보호자 응답을 확인한 뒤 상담을 저장할 수 있어요.</p>` : ""}
                </div>
              </section>

              <section class="flow-step" data-step="3">
                <div class="flow-head"><span class="flow-num">3</span><div><h3>어르신의 희망 지원 확인</h3><p>어르신이 원하는 도움과 현재 서비스 이용 여부를 적어 주세요.</p></div></div>
                <div class="flow-body">
                  <div class="form-grid">
                    <label class="field wide"><span>희망 지원</span>
                      <input id="case-desired" class="input" type="text" maxlength="300" placeholder="예: 가정 식사 지원, 주 1회 안부 전화" value="${esc(consult ? consult.desired_support : "")}" ${canSave ? "" : "disabled"} />
                    </label>
                    <label class="field"><span>서비스 이용 여부</span>
                      <select id="case-usage" class="input" ${canSave ? "" : "disabled"}>
                        <option value="unknown" ${usage === "unknown" ? "selected" : ""}>아직 확인하지 못했어요</option>
                        <option value="currently_using" ${usage === "currently_using" ? "selected" : ""}>이미 이용 중이에요</option>
                        <option value="not_using" ${usage === "not_using" ? "selected" : ""}>이용하지 않아요</option>
                      </select>
                    </label>
                  </div>
                  ${!canSave ? `<p class="fine-print">${icon("info", 13)}${c.status === "guardian_pending" ? "보호자 응답을 기다리는 중이에요." : c.status === "guardian_responded" ? "보호자 응답을 먼저 확인해 주세요." : c.status === "participation_withdrawn" ? "참여 철회로 입력할 수 없어요." : "지금은 입력할 수 없어요."}</p>` : ""}
                </div>
              </section>

              <section class="flow-step" data-step="4">
                <div class="flow-head"><span class="flow-num">4</span><div><h3>맞춤형 복지서비스 찾기</h3><p>지역과 키워드로 찾고, 추천 근거를 확인해 상담에 연결하세요.</p></div></div>
                <div class="flow-body">
                  <div class="attached-block"><h4>이 케이스에 연결된 근거 <span id="wf-attached-count">${welfareEvidence.length}</span></h4><div id="wf-attached">${renderAttachedList(welfareEvidence)}</div></div>
                  <form id="wf-form" class="wf-form">
                    <label class="field"><span>지역</span><input id="wf-region" class="input" type="text" maxlength="60" value="${esc(caseState.welfare.query.region)}" placeholder="예: 서울 중구" /></label>
                    <label class="field"><span>키워드</span><input id="wf-keyword" class="input" type="text" maxlength="60" value="${esc(caseState.welfare.query.keyword)}" placeholder="예: 식사 지원" /></label>
                    <button type="submit" class="btn btn-primary" id="wf-search-btn">${icon("search", 17)}검색</button>
                  </form>
                  <details class="wf-options">
                    <summary>조회 조건 더 보기</summary>
                    <div class="wf-options-grid">
                      <label class="field"><span>조회 시나리오</span>
                        <select id="wf-scenario" class="input">
                          <option value="normal" ${caseState.welfare.query.scenario === "normal" ? "selected" : ""}>정상 조회</option>
                          <option value="empty" ${caseState.welfare.query.scenario === "empty" ? "selected" : ""}>결과 없음</option>
                          <option value="missing_detail" ${caseState.welfare.query.scenario === "missing_detail" ? "selected" : ""}>상세 정보 누락</option>
                          <option value="auth_fail" ${caseState.welfare.query.scenario === "auth_fail" ? "selected" : ""}>인증 실패</option>
                          <option value="partial" ${caseState.welfare.query.scenario === "partial" ? "selected" : ""}>부분 결과</option>
                        </select>
                      </label>
                      <label class="field"><span>데이터</span>
                        <select id="wf-dataset" class="input">
                          <option value="auto" ${caseState.welfare.query.dataset === "auto" ? "selected" : ""}>자동 (가상 DEMO)</option>
                          <option value="real" ${caseState.welfare.query.dataset === "real" ? "selected" : ""}>실데이터만 (현재 없음)</option>
                        </select>
                      </label>
                    </div>
                  </details>
                  <div id="wf-results"></div>
                </div>
              </section>

              <section class="flow-step" data-step="5">
                <div class="flow-head"><span class="flow-num">5</span><div><h3>상담 내용 저장</h3><p>상담 내용과 향후 조치를 기록하세요.</p></div>${consult ? HY.pill(`저장됨 · v${consult.version}`, "ok", "save") : HY.pill("미저장", "muted")}</div>
                <div class="flow-body">
                  <label class="field"><span>상담 내용 <em>*</em></span>
                    <textarea id="case-consult-text" class="input textarea" rows="4" maxlength="2000" placeholder="통화·방문 상담 내용, 어르신의 상황과 의견을 적어 주세요." ${canSave ? "" : "disabled"}>${esc(consult ? consult.consultation_text : "")}</textarea>
                  </label>
                  <div class="form-actions">
                    <button type="button" class="btn btn-primary" id="case-save" ${canSave ? "" : "disabled"}>${icon("save", 17)}${consult ? "상담 수정 저장" : "상담 저장"}</button>
                    ${!canSave ? `<span class="form-hint">${icon("info", 14)}${c.status === "guardian_pending" ? "보호자 응답을 기다리는 중이에요." : c.status === "guardian_responded" ? "보호자 응답을 먼저 확인해 주세요." : c.status === "participation_withdrawn" ? "참여 철회로 저장할 수 없어요." : "지금은 저장할 수 없어요."}</span>` : ""}
                  </div>
                  ${
                    consult && (consult.history || []).length > 1
                      ? `<details class="tech-details"><summary>${icon("clock", 15)}이전 상담 이력 보기 (${consult.history.length}건)</summary><div class="tech-details-body"><ul class="history-list">${consult.history
                          .slice()
                          .reverse()
                          .map((h) => `<li><span class="ver">v${h.version}</span><div><strong>${esc(HY.fmtShortDateTime(h.created_at))}</strong><p>${esc((h.payload && h.payload.consultation_text) || "")}</p><small>희망 지원: ${esc((h.payload && h.payload.desired_support) || "—")} · 재연락: ${esc((h.payload && h.payload.recontact_date) || "—")} · 이용 여부: ${esc(HY.USAGE_LABELS[h.payload && h.payload.service_usage_status] || "—")}</small></div></li>`)
                          .join("")}</ul></div></details>`
                      : ""
                  }
                </div>
              </section>

              <section class="flow-step" data-step="6">
                <div class="flow-head"><span class="flow-num">6</span><div><h3>재연락 일정 등록</h3><p>다음 연락 날짜를 정해 주세요.</p></div>${c.status === "recontact_planned" ? HY.pill("등록 완료", "ok", "check") : ""}</div>
                <div class="flow-body">
                  ${
                    canRecontact
                      ? `<div class="recontact-row">
                          <label class="field"><span>재연락 예정일</span><input id="case-recontact-date" class="input" type="date" value="${esc(recontactSaved)}" /></label>
                          <button type="button" class="btn btn-primary" id="case-recontact">${icon("calendar", 17)}재연락 등록</button>
                        </div>`
                      : c.status === "recontact_planned"
                      ? `<div class="recontact-done">${icon("calendar", 18)}<div><strong>${esc(HY.fmtDateFull(recontactSaved || c.recontact_planned_at))}</strong><span>재연락 예정일이 등록됐어요. 날짜를 바꾸려면 상담을 수정 저장해 주세요.</span></div></div>`
                      : `<div class="waiting-box">${icon("clock", 18)}<span>상담을 저장한 뒤 재연락 일정을 등록할 수 있어요.</span></div>`
                  }
                </div>
              </section>
            </div>

            ${
              simEvents.length
                ? `<details class="tech-details sim-tools">
                    <summary>${icon("sliders", 16)}시연 도구 · 상태 변경 이벤트</summary>
                    <div class="tech-details-body sim-event-list">
                      ${simEvents.map((e) => `<div class="sim-event"><div><strong>${esc(e.label)}</strong><p>${esc(e.desc)}</p></div><button type="button" class="btn btn-ghost btn-sm" data-sim-event="${esc(e.key)}">실행</button></div>`).join("")}
                    </div>
                  </details>`
                : ""
            }
          </div>`;

        // bind
        main.querySelector("#case-back").addEventListener("click", () => HY.go("#/worker/cases"));
        main.querySelector("#case-to-detail").addEventListener("click", () => HY.go(`/worker/participant/${encodeURIComponent(pid)}`.replace(/^/, "#")));
        const staleBtn = main.querySelector("#case-stale-refresh");
        if (staleBtn) staleBtn.addEventListener("click", () => refreshCase({ rerender: true, force: true }));

        const confirmBtn = main.querySelector("#case-confirm");
        if (confirmBtn) {
          confirmBtn.addEventListener("click", async () => {
            await HY.withBusy(confirmBtn, async () => {
              try {
                const res = await HY.api(`/api/cases/${encodeURIComponent(c.id)}/confirm`, { method: "POST", body: { note: "보호자 응답 확인" } });
                HY.toast(res.duplicate ? "이미 확인된 건이에요." : "보호자 응답을 확인했어요. 이제 상담을 저장할 수 있어요.", "success");
                await refreshCase({ rerender: true, force: true });
              } catch (err) {
                HY.toast(err.message, "error");
              }
            });
          });
        }
        const saveBtn = main.querySelector("#case-save");
        if (saveBtn) {
          saveBtn.addEventListener("click", async () => {
            const text = main.querySelector("#case-consult-text").value.trim();
            const desired = main.querySelector("#case-desired").value.trim();
            const usageVal = main.querySelector("#case-usage").value;
            const recontactVal = main.querySelector("#case-recontact-date") ? main.querySelector("#case-recontact-date").value || null : recontactSaved || null;
            if (!text) {
              HY.toast("상담 내용을 입력해 주세요.", "warn");
              main.querySelector("#case-consult-text").focus();
              return;
            }
            await HY.withBusy(saveBtn, async () => {
              try {
                const res = await HY.api(`/api/cases/${encodeURIComponent(c.id)}/consultation`, {
                  method: "POST",
                  body: { consultation_text: text, desired_support: desired, recontact_date: recontactVal, service_usage_status: usageVal },
                });
                HY.toast(res.duplicate ? "변경된 내용이 없어요." : res.changed ? `상담을 저장했어요. (v${res.consultation.version})` : "상담을 저장했어요.", "success");
                await refreshCase({ rerender: true, force: true });
              } catch (err) {
                HY.toast(err.message, "error");
              }
            });
          });
        }
        const recontactBtn = main.querySelector("#case-recontact");
        if (recontactBtn) {
          recontactBtn.addEventListener("click", async () => {
            const dateVal = main.querySelector("#case-recontact-date").value;
            if (!dateVal) {
              HY.toast("재연락 예정일을 선택해 주세요.", "warn");
              return;
            }
            await HY.withBusy(recontactBtn, async () => {
              try {
                const res = await HY.api(`/api/cases/${encodeURIComponent(c.id)}/recontact`, { method: "POST", body: { recontact_date: dateVal } });
                HY.toast(res.duplicate ? "이미 같은 날짜로 등록되어 있어요." : `재연락 예정일을 ${HY.fmtDate(res.recontact_date)}(으)로 등록했어요.`, "success");
                await refreshCase({ rerender: true, force: true });
              } catch (err) {
                HY.toast(err.message, "error");
              }
            });
          });
        }
        HY.qsa("[data-sim-event]", main).forEach((btn) => {
          btn.addEventListener("click", async () => {
            const key = btn.dataset.simEvent;
            const meta = simEvents.find((e) => e.key === key);
            const ok = await HY.confirm({
              title: meta ? meta.label : "시연 이벤트 실행",
              body: `<p>${esc(meta ? meta.desc : "")}</p><p class="muted-text">가상 시연용 상태 변경이며 실제 연락이나 공유 조치는 실행되지 않아요.</p>`,
              confirmLabel: "실행",
              tone: "danger",
            });
            if (!ok) return;
            await HY.withBusy(btn, async () => {
              try {
                const res = await HY.api(`/api/cases/${encodeURIComponent(c.id)}/events`, { method: "POST", body: { event_type: key, detail: {} } });
                HY.toast(res.state_changed ? `${res.label || key} 이벤트를 실행했어요.` : res.accepted ? "이미 반영된 이벤트예요." : "참여가 비활성 상태라 반영되지 않았어요.", res.state_changed ? "success" : "info");
                await refreshCase({ rerender: true, force: true });
              } catch (err) {
                HY.toast(err.message, "error");
              }
            });
          });
        });

        // welfare search
        const wfForm = main.querySelector("#wf-form");
        wfForm.addEventListener("submit", async (ev) => {
          ev.preventDefault();
          const w = caseState.welfare;
          w.query = {
            region: main.querySelector("#wf-region").value.trim() || "서울 중구",
            keyword: main.querySelector("#wf-keyword").value.trim() || "식사 지원",
            scenario: main.querySelector("#wf-scenario").value || "normal",
            dataset: main.querySelector("#wf-dataset").value || "auto",
          };
          w.loading = true;
          w.error = null;
          w.result = null;
          w.selected = new Set();
          renderWelfareResults();
          const btn = main.querySelector("#wf-search-btn");
          await HY.withBusy(btn, async () => {
            try {
              const params = new URLSearchParams(w.query);
              w.result = await HY.api(`/api/welfare/search?${params.toString()}`);
            } catch (err) {
              w.error = err.message;
            } finally {
              w.loading = false;
              if (!destroyed) renderWelfareResults();
            }
          });
        });
        renderWelfareResults();
      }

      function renderWelfareResults() {
        const box = main.querySelector("#wf-results");
        if (!box || !caseState) return;
        const w = caseState.welfare;
        if (w.loading) {
          box.innerHTML = `<div class="loading-block"><span class="spinner"></span>복지서비스를 찾고 있어요…</div>`;
          return;
        }
        if (w.error) {
          box.innerHTML = HY.emptyState("alert", "검색에 실패했어요", esc(w.error));
          return;
        }
        if (!w.result) {
          box.innerHTML = `<p class="wf-hint">${icon("search", 15)}지역과 키워드를 입력해 검색해 보세요. 현재는 가상 DEMO 자료만 제공돼요.</p>`;
          return;
        }
        const r = w.result;
        const cards = r.cards || [];
        const cd = caseState.cd;
        const caseId = cd && cd.case ? cd.case.id : null;
        const cardsHTML = cards.length
          ? cards
              .map((c) => {
                const checked = w.selected.has(c.card_key);
                const expanded = w.expanded.has(c.card_key);
                return `<article class="welfare-card ${checked ? "selected" : ""}" data-welfare-card="${esc(c.card_key)}">
                  <div class="welfare-card-head">
                    <label class="welfare-check"><input type="checkbox" data-welfare-check="${esc(c.card_key)}" ${checked ? "checked" : ""} ${caseId ? "" : "disabled"} /><span>상담 근거로 선택</span></label>
                    <div class="welfare-badges"><span class="badge badge-soft">${c.kind === "institution" ? "기관" : "서비스"}</span>${c.is_virtual ? '<span class="badge badge-demo">DEMO</span>' : ""}</div>
                  </div>
                  <h4>${esc(c.title)}</h4>
                  <dl class="welfare-facts">
                    <div><dt>지원 대상</dt><dd>${esc(c.eligibility_label || "확인 필요")}</dd></div>
                    <div><dt>신청 방법</dt><dd>${esc(c.application_label || "확인 필요")}</dd></div>
                    <div><dt>출처</dt><dd>${esc(c.source_label || "—")}</dd></div>
                  </dl>
                  ${(c.questions || []).length ? `<div class="welfare-questions"><strong>확인이 필요한 내용</strong><ul>${c.questions.map((q) => `<li>${esc(q)}</li>`).join("")}</ul></div>` : ""}
                  <button type="button" class="link-btn" data-welfare-toggle="${esc(c.card_key)}">${expanded ? "상세보기 접기" : "상세보기"}</button>
                  ${
                    expanded
                      ? `<div class="welfare-detail">
                          <p><strong>설명</strong> ${esc(c.summary || "—")}</p>
                          <p><strong>추천 근거</strong> ${esc(c.support_basis || "제공된 근거 없음")}</p>
                          <p><strong>문의처</strong> ${esc(c.contact_label || "확인 필요")}</p>
                          <p><strong>배달 가능</strong> ${esc(c.delivery_label || "확인 필요")}</p>
                          <p><strong>원문 링크</strong> ${esc(c.original_link_label || "원문 링크 없음")}</p>
                          ${c.source_note ? `<p class="fine-print">${icon("info", 13)}${esc(c.source_note)}</p>` : ""}
                        </div>`
                      : ""
                  }
                </article>`;
              })
              .join("")
          : HY.emptyState("search", "검색 결과가 없어요", "다른 지역이나 키워드로 검색해 보세요. 결과가 없는 조회에는 근거를 붙이지 않아요.");
        const steps = r.steps || [];
        box.innerHTML = `
          <div class="wf-meta">
            <span class="pill pill-soft">${esc(r.dataset_label || r.dataset || "")}</span>
            <span class="pill pill-${r.approved_real_data ? "ok" : "warn"}">${r.approved_real_data ? "승인 실데이터" : "가상 DEMO 자료만"}</span>
            ${(r.missing || []).length ? `<span class="pill pill-warn">확인 필요 ${r.missing.length}건</span>` : ""}
            <details class="wf-steps"><summary>조회 과정 ${steps.length}단계</summary><ol class="lookup-steps">${steps.map((s) => `<li class="lookup-step step-${esc(s.status || "")}"><span class="lookup-step-num">${esc(String(s.step || ""))}</span><div><strong>${esc(s.label || s.key || "")}</strong><p>${esc(s.message || "")}</p></div></li>`).join("")}</ol></details>
          </div>
          ${r.real_data_note ? `<p class="fine-print">${icon("info", 13)}${esc(r.real_data_note)}</p>` : ""}
          <div class="wf-attach-bar">
            <span><strong>선택한 근거 ${w.selected.size}건</strong> · ${caseId ? "선택한 카드를 이 케이스에 연결해요." : "열린 케이스가 없어 연결할 수 없어요."}</span>
            <button type="button" class="btn btn-primary btn-sm" id="wf-attach" ${!caseId || !w.selected.size ? "disabled" : ""}>${icon("link", 15)}선택한 근거 연결</button>
          </div>
          <div class="welfare-cards">${cardsHTML}</div>
          <details class="tech-details"><summary>${icon("info", 15)}안내 및 AI 요약</summary><div class="tech-details-body"><p class="fine-print">${esc(r.safety_note || "")}</p><p class="fine-print">${esc(r.notice || "")}</p><p class="fine-print">AI 요약: ${esc((r.ai_summary && r.ai_summary.reason) || "사용하지 않음 (앱 LLM 호출 0회)")}</p></div></details>`;

        HY.qsa("[data-welfare-check]", box).forEach((cb) => {
          cb.addEventListener("change", () => {
            const key = cb.dataset.welfareCheck;
            if (cb.checked) w.selected.add(key);
            else w.selected.delete(key);
            const card = cb.closest(".welfare-card");
            if (card) card.classList.toggle("selected", cb.checked);
            const bar = box.querySelector(".wf-attach-bar");
            if (bar) {
              const strong = bar.querySelector("strong");
              if (strong) strong.textContent = `선택한 근거 ${w.selected.size}건`;
              const btn = bar.querySelector("#wf-attach");
              if (btn) btn.disabled = !caseId || !w.selected.size;
            }
          });
        });
        HY.qsa("[data-welfare-toggle]", box).forEach((btn) => {
          btn.addEventListener("click", () => {
            const key = btn.dataset.welfareToggle;
            if (w.expanded.has(key)) w.expanded.delete(key);
            else w.expanded.add(key);
            renderWelfareResults();
          });
        });
        const attachBtn = box.querySelector("#wf-attach");
        if (attachBtn) {
          attachBtn.addEventListener("click", async () => {
            if (!caseId) return;
            await HY.withBusy(attachBtn, async () => {
              try {
                const res = await HY.api(`/api/cases/${encodeURIComponent(caseId)}/welfare-evidence`, {
                  method: "POST",
                  body: { lookup_id: r.lookup_id, card_keys: Array.from(w.selected) },
                });
                HY.toast(`${(res.attached || []).length}건의 복지서비스 근거를 연결했어요.`, "success");
                w.selected.clear();
                await refreshCase({ rerender: false, force: true });
                renderWelfareResults();
              } catch (err) {
                HY.toast(err.message, "error");
              }
            });
          });
        }
      }

      async function refreshCase(opts) {
        opts = opts || {};
        if (!caseState || !caseState.entry.case) return;
        if (caseRefreshing) return;
        caseRefreshing = true;
        try {
          const caseId = caseState.entry.case.id;
          const cd = await HY.api(`/api/cases/${encodeURIComponent(caseId)}`);
          if (destroyed || !caseState) return;
          caseState.cd = cd;
          caseState.entry.case = cd.case;
          try {
            const dash = await HY.api("/api/dashboard");
            dashboard = dash;
            updateNotifBadge();
            const entry = dash.participants.find((p) => p.participant.id === caseState.pid);
            if (entry) caseState.entry = entry;
          } catch (e) {
            /* best effort */
          }
          if (opts.rerender) {
            renderCase();
          } else {
            const attachedBox = main.querySelector("#wf-attached");
            if (attachedBox) attachedBox.innerHTML = renderAttachedList(cd.welfare_evidence || []);
            const count = main.querySelector("#wf-attached-count");
            if (count) count.textContent = String((cd.welfare_evidence || []).length);
            const stepper = main.querySelector(".case-stepper-card");
            if (stepper) stepper.innerHTML = HY.stepsHTML(HY.caseStepStates(cd.case, cd.transitions, cd.guardian_responses || []), "steps-wide");
          }
        } catch (err) {
          if (err.status !== 401) HY.toast(err.message, "error");
        } finally {
          caseRefreshing = false;
        }
      }

      async function showCase(pid) {
        currentPage = "case";
        currentKey = `case:${pid}`;
        detail = null;
        destroyReplays();
        setActiveNav("case");
        titleEl.textContent = "케이스";
        subEl.textContent = "왜 연락해야 하는지부터 상담·재연락까지 순서대로 처리하세요.";
        main.innerHTML = `<div class="loading-block"><span class="spinner"></span>케이스를 불러오고 있어요…</div>`;
        try {
          caseState = await loadCase(pid);
        } catch (err) {
          main.innerHTML = `<div class="panel">${HY.emptyState("alert", "케이스를 불러오지 못했어요", esc(err.message))}</div>`;
          return;
        }
        if (destroyed) return;
        renderCase();
      }

      /* ================================================= PARTICIPANT DETAIL */
      function detailQuery(source) {
        return `?source=${encodeURIComponent(source)}`;
      }

      async function loadDetail(pid, source) {
        const dash = await ensureDashboard(false);
        const entry = dash.participants.find((p) => p.participant.id === pid);
        if (!entry) {
          const err = new Error("대상자를 찾을 수 없어요.");
          err.code = "not_found";
          throw err;
        }
        const q = detailQuery(source);
        const eps = ["baseline", "daily", "trends", "gait-stability", "anomalies", "observation-status"];
        const results = await Promise.allSettled(eps.map((ep) => HY.api(`/api/participants/${encodeURIComponent(pid)}/${ep}${q}`)));
        const data = { pid, source, entry, errors: {} };
        eps.forEach((ep, i) => {
          const key = ep === "gait-stability" ? "gait" : ep === "observation-status" ? "obs" : ep;
          if (results[i].status === "fulfilled") data[key] = results[i].value;
          else {
            data[key] = null;
            data.errors[key] = results[i].reason;
          }
        });
        data.caseDetail = null;
        data.caseError = null;
        if (entry.case) {
          try {
            data.caseDetail = await HY.api(`/api/cases/${encodeURIComponent(entry.case.id)}`);
          } catch (err) {
            data.caseError = err;
          }
        }
        return data;
      }

      function detailHeadPills() {
        if (!detail) return "";
        const entry = detail.entry;
        const rtEntry = rtEntryOf(detail.pid);
        const rt = rtEntry ? rtEntry.realtime : null;
        const caseInfo = (detail.caseDetail && detail.caseDetail.case) || entry.case;
        const latest = (detail.baseline && detail.baseline.latest) || entry.today || {};
        const pills = [];
        pills.push(HY.pill(latest.result_status || latest.activity_status || "확인 중", HY.resultTone(latest.result_status || latest.activity_status), "activity"));
        if (caseInfo) pills.push(HY.pill(caseInfo.status_label || HY.CASE_STATUS_LABELS[caseInfo.status] || caseInfo.status, HY.caseTone(caseInfo.status), "shield"));
        if (rt && rt.connection_status === "connected" && rt.display && ["walking", "standing"].includes(rt.display.state)) pills.push(HY.pill(rt.display.label, HY.displayTone(rt.display.state), "footsteps"));
        return pills.join("");
      }

      function renderSummaryView(body) {
        const entry = detail.entry;
        const b = detail.baseline || {};
        const d = detail.daily || {};
        const t = detail.trends || {};
        const latest = b.latest || entry.today || {};
        const days = d.days || entry.timeline || [];
        const hasSteps = latest.steps !== null && latest.steps !== undefined;
        const trends = t.trends || b.trends || {};
        const cd = detail.caseDetail;
        const c = (cd && cd.case) || entry.case;
        const gResp = (cd && cd.guardian_response) || entry.guardian_response;
        const consult = cd && cd.consultation;
        const today = mergedToday(entry, rtEntryOf(detail.pid));
        const headline = HY.humanReason(today, c, gResp);
        const rubric = (dashboard && dashboard.score_rubric) || null;
        const stability = (detail.gait && detail.gait.stability) || {};
        const stMetrics = stability.metrics || {};
        const stKeys = Object.keys(stMetrics);
        const rtEntry = rtEntryOf(detail.pid);
        const rt = rtEntry ? rtEntry.realtime : null;

        const stabilityCards = stKeys
          .map((k) => {
            const m = stMetrics[k] || {};
            const tone = m.status === "within_usual_range_demo" ? "ok" : m.status === "change_watch_demo" ? "warn" : m.status === "value_only_threshold_unconfirmed" ? "info" : "muted";
            return `<div class="st-mini">
              <div class="st-mini-head"><span>${esc(m.label || k)}</span><span class="pill pill-${tone}">${esc(HY.STABILITY_STATUS_LABELS[m.status] || m.status || "—")}</span></div>
              <div class="st-mini-main"><strong>${m.current !== null && m.current !== undefined ? HY.fmtNum(m.current, 3) : "미측정"}</strong><em>${esc(m.unit || "")}</em></div>
              <p>${m.median !== null && m.median !== undefined ? `평소 ${HY.fmtNum(m.median, 3)} · ${m.change_pct !== null && m.change_pct !== undefined ? HY.fmtPct(m.change_pct, 1) : "—"}` : "평소 기준선이 아직 없어요"}</p>
            </div>`;
          })
          .join("");

        body.innerHTML = `
          <section class="first-check">
            <span class="first-check-ico">${icon("alert", 22)}</span>
            <div><span class="first-check-label">가장 먼저 확인할 내용</span><p>${esc(headline)}</p></div>
          </section>
          <div class="summary-grid">
            <div class="summary-card"><span>오늘 걸음</span><strong>${hasSteps ? `${HY.fmtInt(latest.steps)}<small>걸음</small>` : "측정 안 됨"}</strong><em>${latest.m !== null && latest.m !== undefined ? `평소 ${HY.fmtInt(latest.m)}걸음` : "기준선 없음"}</em></div>
            <div class="summary-card"><span>활동량 감소율</span><strong class="${hasSteps && latest.decrease_rate_pct > 0 ? "tone-bad" : ""}">${hasSteps && latest.decrease_rate_pct !== null && latest.decrease_rate_pct !== undefined ? `${HY.fmtNum(latest.decrease_rate_pct, 1)}%` : "—"}</strong><em>${hasSteps && latest.decrease_rate_pct !== null && latest.decrease_rate_pct !== undefined ? (Number(latest.decrease_rate_pct) > 0 ? "평소보다 적어요" : "평소와 비슷해요") : "계산할 수 없어요"}</em></div>
            <div class="summary-card"><span>판정 결과</span><strong>${esc(latest.result_status || latest.activity_status || "확인 중")}</strong><em>${esc(latest.observation_quality || "")}</em></div>
            <div class="summary-card"><span>최근 7일 평균</span><strong>${trends["7d"] && trends["7d"].mean_steps_per_valid_day !== null && trends["7d"].mean_steps_per_valid_day !== undefined ? `${HY.fmtInt(trends["7d"].mean_steps_per_valid_day)}<small>걸음</small>` : "측정 안 됨"}</strong><em>유효 ${trends["7d"] ? HY.fmtInt(trends["7d"].valid_days) : "0"}일</em></div>
          </div>
          <section class="panel">
            <div class="panel-head">
              <div><h3>최근 활동량</h3><p>${esc(b.series ? `${b.series.start_date} ~ ${b.series.end_date}` : "")} · 가상 일별 데이터</p></div>
              <div class="chart-legend inline">
                <span class="legend-item"><i style="background:#0E9F8E"></i>평소 범위</span>
                <span class="legend-item"><i style="background:#E5484D"></i>활동 감소 신호</span>
                <span class="legend-item"><i style="background:#F08A24"></i>하락 관찰·기기 확인</span>
                <span class="legend-item"><i class="hatch"></i>기록 없음</span>
                <span class="legend-item"><i class="dash"></i>평소 걸음</span>
              </div>
            </div>
            ${HY.charts.dailyBars({ days, height: 250 })}
          </section>
          <div class="two-col">
            <section class="panel">
              <div class="panel-head"><div><h3>보행 안정성 변화</h3><p>${esc(stability.threshold_basis === "demo_thresholds_unvalidated" ? "시연용 기준 · 실측 검증 전" : stability.threshold_basis === "real_thresholds_unconfirmed" ? "실측 기준 미확정" : "센서 데이터 필요")}</p></div></div>
              ${
                stKeys.length
                  ? `<div class="st-mini-grid">${stabilityCards}</div>`
                  : `<p class="muted-text">보행 안정성 지표가 없어요.</p>`
              }
              ${rt && rt.gait_features && rt.pressure_available !== false ? `<p class="fine-print">${icon("info", 13)}실시간 센서의 보행 특징은 ‘실시간 AI 분석’ 또는 상세 분석에서 확인할 수 있어요.</p>` : ""}
              <p class="fine-print">${icon("info", 13)}보행 지표만으로 질환·낙상 위험을 확정하지 않아요.</p>
            </section>
            <section class="panel">
              <div class="panel-head"><h3>보호자 응답 상태</h3>${c ? HY.pill(c.status_label || HY.CASE_STATUS_LABELS[c.status] || c.status, HY.caseTone(c.status), "shield") : HY.pill("케이스 없음", "muted")}</div>
              ${
                gResp
                  ? `<div class="guardian-response-box"><div class="gr-head"><strong>${esc(gResp.response_label || HY.GUARDIAN_RESPONSE_LABELS[gResp.response_type] || gResp.response_type)}</strong><span>${esc(HY.fmtShortDateTime(gResp.created_at))}</span></div>${gResp.message ? `<p>“${esc(gResp.message)}”</p>` : ""}</div>`
                  : c
                  ? `<div class="waiting-box">${icon("clock", 18)}<span>${c.status === "guardian_pending" ? "보호자님의 응답을 기다리고 있어요." : "보호자 확인 없이 복지사에게 전달된 건이에요."}</span></div>`
                  : `<div class="waiting-box">${icon("checkCircle", 18)}<span>지금은 확인이 필요한 건이 없어요.</span></div>`
              }
              ${c ? `<button type="button" class="btn btn-primary btn-sm" data-go-case="${esc(detail.pid)}">${icon("folder", 15)}케이스 열기</button>` : ""}
            </section>
          </div>
          <div class="two-col">
            <section class="panel">
              <div class="panel-head"><h3>돌봄 필요도 근거</h3>${HY.pill(rubric && rubric.total === null ? "합산 보류" : "산출됨", "warn")}</div>
              ${
                rubric
                  ? `<ul class="rubric-list">${(rubric.items || []).map((it) => `<li><span>${esc(it.label)} <em>${it.weight}점</em></span><strong>${esc(it.status)}</strong><small>${esc(it.missing || "")}</small></li>`).join("")}</ul><p class="fine-print">${icon("info", 13)}${esc(rubric.note || "")}</p>`
                  : `<p class="muted-text">산식 정보가 없어요.</p>`
              }
            </section>
            <section class="panel">
              <div class="panel-head"><h3>최근 상담 기록</h3>${consult ? HY.pill(`v${consult.version}`, "ok") : HY.pill("상담 없음", "muted")}</div>
              ${
                consult
                  ? `<div class="consult-summary"><p class="consult-text">${esc(consult.consultation_text)}</p><div class="consult-meta"><span>${icon("handHeart", 14)}${esc(consult.desired_support || "희망 지원 미입력")}</span><span>${icon("calendar", 14)}재연락 ${esc(consult.recontact_date ? HY.fmtDate(consult.recontact_date) : "미정")}</span><span>${icon("clock", 14)}${esc(HY.fmtShortDateTime(consult.updated_at))}</span></div></div>`
                  : `<div class="waiting-box">${icon("chat", 18)}<span>아직 저장된 상담 기록이 없어요.</span></div>`
              }
              ${c ? `<button type="button" class="btn btn-ghost btn-sm" data-go-case="${esc(detail.pid)}">${icon("edit", 15)}${consult ? "상담 이어서 작성" : "상담 작성하기"}</button>` : ""}
            </section>
          </div>`;

        HY.qsa("[data-go-case]", body).forEach((btn) => btn.addEventListener("click", () => HY.go(`#/worker/cases/${encodeURIComponent(btn.dataset.goCase)}`)));
      }

      function renderAnalysisView(body) {
        if (!detail.baseline && !detail.daily) {
          body.innerHTML = `
            <div class="tab-toolbar">
              <label class="source-select"><span>데이터 출처</span><select id="detail-source" class="input">${SOURCE_OPTIONS.map((o) => `<option value="${o.value}" ${o.value === detailSource ? "selected" : ""}>${esc(o.label)}</option>`).join("")}</select></label>
            </div>
            <div class="panel">${HY.emptyState("alert", "이 출처의 데이터를 불러오지 못했어요", esc(detail.errors.baseline ? detail.errors.baseline.message : "데이터를 불러오지 못했어요."))}</div>`;
          bindSourceSelect(body);
          return;
        }
        const b = detail.baseline || {};
        const d = detail.daily || {};
        const t = detail.trends || {};
        const latest = b.latest || {};
        const metrics = b.baseline_metrics || {};
        const metricKeys = Object.keys(metrics);
        const trends = t.trends || b.trends || {};
        const obs = b.observation_status || (detail.obs && detail.obs.observation_status) || {};
        const a = detail.anomalies;
        const g = detail.gait;
        const rtEntry = rtEntryOf(detail.pid);
        const rt = rtEntry ? rtEntry.realtime : null;

        const metricRows = metricKeys
          .map((k) => {
            const m = metrics[k] || {};
            const statusLabel = HY.BASELINE_STATUS_LABELS[m.status] || m.status || "—";
            const tone = m.status === "ready" ? "ok" : m.status === "forming" ? "info" : m.status === "no_current" ? "warn" : "muted";
            return `<tr>
              <td><strong>${esc(m.label || k)}</strong><span class="unit">${esc(m.unit || "")}</span></td>
              <td class="num">${m.latest !== null && m.latest !== undefined ? HY.fmtNum(m.latest, 2) : unmeasured()}</td>
              <td class="num">${m.median !== null && m.median !== undefined ? HY.fmtNum(m.median, 2) : unmeasured()}</td>
              <td class="num">${m.decrease_rate_pct !== null && m.decrease_rate_pct !== undefined ? HY.fmtPct(m.decrease_rate_pct, 1) : "—"}</td>
              <td class="num">${m.modified_z !== null && m.modified_z !== undefined ? HY.fmtNum(m.modified_z, 2) : "—"}</td>
              <td class="num">${HY.fmtInt(m.valid_observation_count || 0)}일</td>
              <td><span class="pill pill-${tone}">${esc(statusLabel)}</span></td>
            </tr>`;
          })
          .join("");

        const trendCard = (label, tr) => {
          if (!tr) return "";
          return `<div class="trend-card">
            <div class="trend-head"><span>${esc(label)}</span><em>${esc(tr.start_date || "")} ~ ${esc(tr.end_date || "")}</em></div>
            <div class="trend-main"><strong>${tr.mean_steps_per_valid_day !== null && tr.mean_steps_per_valid_day !== undefined ? `${HY.fmtInt(tr.mean_steps_per_valid_day)}걸음` : "측정 안 됨"}</strong><span>유효일 평균</span></div>
            <div class="trend-grid">
              <div><span>유효일</span><strong>${HY.fmtInt(tr.valid_days)}일</strong></div>
              <div><span>결측·불충분</span><strong>${HY.fmtInt((tr.missing_days || 0) + (tr.insufficient_days || 0))}일</strong></div>
              <div><span>평소 대비</span><strong>${tr.change_rate_pct !== null && tr.change_rate_pct !== undefined ? `${HY.fmtNum(tr.change_rate_pct, 1)}% 감소` : "—"}</strong></div>
              <div><span>활동 신호</span><strong>${HY.fmtInt(tr.activity_signal_days)}일</strong></div>
            </div>
          </div>`;
        };

        const anomaliesHTML = a
          ? `
            <div class="summary-grid">
              <div class="summary-card"><span>결과 상태</span><strong>${esc(a.latest.result_status || "—")}</strong><em>${esc(a.latest.activity_status || "")}</em></div>
              <div class="summary-card"><span>활동 확인 신호</span><strong class="${a.latest.activity_signal ? "tone-bad" : ""}">${a.latest.activity_signal ? "있음" : "없음"}</strong><em>${(a.latest.signal_rules || []).map((r) => esc(HY.ruleLabel(r))).join(" · ") || "규칙 충족 없음"}</em></div>
              <div class="summary-card"><span>기기 확인</span><strong class="${a.latest.device_check ? "tone-orange" : ""}">${a.latest.device_check ? "필요" : "해당 없음"}</strong><em>${a.latest.device_check ? `연속 결측 ${a.latest.missing_streak || 0}일` : "결측 신호 없음"}</em></div>
              <div class="summary-card"><span>최신 통계량</span><strong>Z ${a.latest.modified_z !== null && a.latest.modified_z !== undefined ? HY.fmtNum(a.latest.modified_z, 2) : "—"}</strong><em>x ${HY.fmtInt(a.latest.x)} / m ${HY.fmtInt(a.latest.m)} · S ${HY.fmtNum(a.latest.cusum_s, 2)}</em></div>
            </div>
            <div class="callout callout-soft"><div><strong>판정 근거</strong><p>${esc(a.latest.reason || "—")}</p></div><div><strong>다음 행동</strong><p>${esc(a.latest.next_action || "—")}</p></div></div>
            <div class="two-col">
              <section class="panel inner-panel">
                <div class="panel-head"><h3 class="sub-title">활동 확인 신호</h3><span class="pill pill-${(a.signals || []).length ? "bad" : "ok"}">${(a.signals || []).length}건</span></div>
                ${
                  (a.signals || []).length
                    ? a.signals
                        .map(
                          (s) => `<div class="signal-card"><div class="signal-head"><strong>${esc(HY.fmtDateFull(s.date))}</strong>${HY.pill(s.result_status || "활동 확인", HY.resultTone(s.result_status), "activity")}</div><div class="signal-rules">${(s.signal_rules || []).map((r) => `<span class="chip chip-red">${esc(HY.ruleLabel(r))}</span>`).join("")}</div><div class="signal-stats"><div><span>걸음 수 x</span><strong>${HY.fmtInt(s.x)}</strong></div><div><span>평소 m</span><strong>${HY.fmtInt(s.m)}</strong></div><div><span>평소 대비</span><strong>${s.decrease_rate_pct !== null && s.decrease_rate_pct !== undefined ? `${HY.fmtNum(s.decrease_rate_pct, 1)}% 감소` : "—"}</strong></div><div><span>Z / d / S</span><strong>${HY.fmtNum(s.z, 2)} / ${HY.fmtNum(s.d, 2)} / ${HY.fmtNum(s.s, 2)}</strong></div></div><p class="signal-reason">${esc(s.reason || "")}</p></div>`
                        )
                        .join("")
                    : `<p class="muted-text">활동 확인 신호가 없어요.</p>`
                }
              </section>
              <section class="panel inner-panel">
                <div class="panel-head"><h3 class="sub-title">기기 결측 이벤트</h3><span class="pill pill-${(a.device_events || []).length ? "warn" : "ok"}">${(a.device_events || []).length}건</span></div>
                ${
                  (a.device_events || []).length
                    ? a.device_events.map((e) => `<div class="signal-card"><div class="signal-head"><strong>${esc(HY.fmtDateFull(e.date))}</strong>${HY.pill("기기 확인", "warn", "wifiOff")}</div><div class="signal-stats"><div><span>연속 결측</span><strong>${HY.fmtInt(e.missing_streak)}일</strong></div><div><span>관측 품질</span><strong>${esc(e.observation_quality || "—")}</strong></div></div><p class="signal-reason">${esc(e.reason || "")}</p></div>`).join("")
                    : `<p class="muted-text">기기 결측 이벤트가 없어요.</p>`
                }
              </section>
            </div>
            <section class="panel inner-panel">
              <div class="panel-head"><div><h3 class="sub-title">최근 30일 이상 탐지 이력</h3><p>날짜별 걸음 수·기준선·통계량·신호 여부</p></div></div>
              <div class="table-scroll tall"><table class="data-table compact"><thead><tr><th>날짜</th><th class="num">걸음 수</th><th>결과 상태</th><th class="num">평소 m</th><th class="num">평소 대비</th><th class="num">Z</th><th class="num">d</th><th class="num">S</th><th>활동 신호</th><th>기기 확인</th></tr></thead><tbody>${(a.history || [])
                .slice()
                .reverse()
                .map(
                  (h) => `<tr class="${h.activity_signal ? "row-signal" : ""}"><td>${esc(h.date)}</td><td class="num">${h.steps !== null && h.steps !== undefined ? HY.fmtInt(h.steps) : unmeasured()}</td><td>${esc(h.result_status || h.activity_status || "—")}</td><td class="num">${h.m !== null && h.m !== undefined ? HY.fmtInt(h.m) : "—"}</td><td class="num">${h.decrease_rate_pct !== null && h.decrease_rate_pct !== undefined ? `${HY.fmtNum(h.decrease_rate_pct, 1)}%` : "—"}</td><td class="num">${h.z !== null && h.z !== undefined ? HY.fmtNum(h.z, 2) : "—"}</td><td class="num">${h.d !== null && h.d !== undefined ? HY.fmtNum(h.d, 2) : "—"}</td><td class="num">${h.s !== null && h.s !== undefined ? HY.fmtNum(h.s, 2) : "—"}</td><td>${h.activity_signal ? '<span class="chip chip-red">신호</span>' : "—"}</td><td>${h.device_check ? '<span class="chip chip-orange">기기 확인</span>' : "—"}</td></tr>`
                )
                .join("")}</tbody></table></div>
            </section>`
          : `<div class="panel">${HY.emptyState("alert", "이상 탐지 데이터를 불러오지 못했어요", esc(detail.errors.anomalies ? detail.errors.anomalies.message : ""))}</div>`;

        const stabilityHTML = g
          ? (() => {
              const st = g.stability || {};
              const metrics = st.metrics || {};
              const keys = Object.keys(metrics);
              const basisLabel = st.threshold_basis === "demo_thresholds_unvalidated" ? "시연용 잠정 기준 (실측 검증 전)" : st.threshold_basis === "real_thresholds_unconfirmed" ? "실측 임계값 미확정 · 값만 제공" : "이 출처는 안정성 판정 제외";
              const cards = keys
                .map((k) => {
                  const m = metrics[k] || {};
                  const tone = m.status === "within_usual_range_demo" ? "ok" : m.status === "change_watch_demo" ? "warn" : m.status === "value_only_threshold_unconfirmed" ? "info" : "muted";
                  const range = m.usual_range || {};
                  const hasRange = range.lower_median_minus_2mad !== null && range.lower_median_minus_2mad !== undefined;
                  return `<div class="metric-card"><div class="metric-head"><span>${esc(m.label || k)}</span><span class="pill pill-${tone}">${esc(HY.STABILITY_STATUS_LABELS[m.status] || m.status || "—")}</span></div><div class="metric-main"><strong>${m.current !== null && m.current !== undefined ? HY.fmtNum(m.current, 3) : "미측정"}</strong><em>${esc(m.unit || "")}</em></div><div class="metric-rows"><div><span>평소 기준선</span><strong>${m.median !== null && m.median !== undefined ? HY.fmtNum(m.median, 3) : "—"}</strong></div><div><span>평소 대비</span><strong>${m.change_pct !== null && m.change_pct !== undefined ? HY.fmtPct(m.change_pct, 1) : "—"}</strong></div><div><span>Modified Z</span><strong>${m.modified_z !== null && m.modified_z !== undefined ? HY.fmtNum(m.modified_z, 2) : "—"}</strong></div><div><span>유효 관측</span><strong>${HY.fmtInt(m.valid_observation_count || 0)}일</strong></div></div><p class="metric-range">${hasRange ? `평소 범위 ${HY.fmtNum(range.lower_median_minus_2mad, 3)} ~ ${HY.fmtNum(range.upper_median_plus_2mad, 3)}` : "평소 범위: 기준선 형성 전"}</p></div>`;
                })
                .join("");
              return `<div class="callout callout-soft">${icon("shield", 18)}<div><strong>보행 안정성 기준: ${esc(basisLabel)}</strong><p>${esc(st.note || g.note || "보행 지표만으로 질환·낙상 위험을 확정하지 않아요.")}</p></div></div><div class="metric-grid">${cards || HY.emptyState("footsteps", "보행 안정성 지표가 없어요")}</div><p class="fine-print">${icon("info", 13)}${esc(g.note || "")}</p>`;
            })()
          : `<div class="panel">${HY.emptyState("alert", "보행 안정성 데이터를 불러오지 못했어요", esc(detail.errors.gait ? detail.errors.gait.message : ""))}</div>`;

        body.innerHTML = `
          <div class="tab-toolbar">
            <label class="source-select"><span>데이터 출처</span><select id="detail-source" class="input">${SOURCE_OPTIONS.map((o) => `<option value="${o.value}" ${o.value === detailSource ? "selected" : ""}>${esc(o.label)}</option>`).join("")}</select></label>
            <span class="toolbar-note">${detailSource === "virtual_demo_30d" ? "가상 일별 데이터 · 30일 시연" : "센서 일별 집계 · 가상 일별 케이스와 별도"}</span>
          </div>
          ${detailSource !== "virtual_demo_30d" ? `<div class="callout callout-info">${icon("info", 16)}<div><strong>센서 일별 데이터 (${esc(HY.sourceLabel(detailSource))})</strong><p>실시간 센서 세션을 날짜별로 합산한 기록이에요. 일별 유효 기준을 통과하지 못한 날은 걸음 수를 0으로 채우지 않고 ‘관측 불충분’으로 보류해요.</p></div></div>` : ""}
          <div class="callout callout-soft"><div><strong>판정 근거</strong><p>${esc(latest.reason || "—")}</p></div><div><strong>다음 행동</strong><p>${esc(latest.next_action || "—")}</p></div></div>
          <div class="two-col">
            <section class="panel inner-panel"><div class="panel-head"><h3 class="sub-title">최근 추세</h3></div><div class="trend-grid-2">${trendCard("최근 7일", trends["7d"])}${trendCard("최근 28일", trends["28d"])}</div></section>
            <section class="panel inner-panel"><div class="panel-head"><h3 class="sub-title">관측 상태</h3><span class="pill pill-soft">${esc(obs.source_note || "")}</span></div><div class="obs-grid"><div><span>유효</span><strong>${HY.fmtInt(obs.quality_counts && obs.quality_counts.valid)}일</strong></div><div><span>데이터 없음</span><strong>${HY.fmtInt(obs.quality_counts && obs.quality_counts.missing)}일</strong></div><div><span>관측 불충분</span><strong>${HY.fmtInt(obs.quality_counts && obs.quality_counts.insufficient)}일</strong></div><div><span>연속 결측</span><strong>${HY.fmtInt(obs.missing_streak || 0)}일</strong></div></div><p class="fine-print">${icon("calendar", 13)}마지막 관측일 ${esc(obs.last_observation_date || "—")} · 마지막 유효 관측일 ${esc(obs.last_valid_observation_date || "—")}</p>${obs.daily_quality ? `<p class="fine-print">${icon("info", 13)}일별 유효성: ${esc(obs.daily_quality)} (${esc(obs.daily_quality_reason_code || "")})</p>` : ""}</section>
          </div>
          <section class="panel inner-panel">
            <div class="panel-head"><div><h3 class="sub-title">개인별 기준선 지표</h3><p>직전 28일 유효 관측 기준 · 값이 없는 지표는 0이 아니라 ‘미측정’으로 표시해요.</p></div></div>
            <div class="table-scroll"><table class="data-table"><thead><tr><th>지표</th><th class="num">최신 값</th><th class="num">평소 기준선</th><th class="num">평소 대비</th><th class="num">Modified Z</th><th class="num">유효 관측</th><th>상태</th></tr></thead><tbody>${metricRows || `<tr><td colspan="7" class="muted-text">기준선 지표가 없어요.</td></tr>`}</tbody></table></div>
          </section>
          <div class="two-col">
            <section class="panel inner-panel"><div class="panel-head"><div><h3 class="sub-title">시간대별 평소 활동량</h3><p>시간대별 기준선 중앙값 (걸음/시간)</p></div></div>${HY.charts.hourBars(b.activity_by_hour_baseline || [])}<p class="fine-print">${icon("info", 13)}${detailSource === "virtual_demo_30d" ? "가상 일별 데이터에는 시간대별 관측이 없어 모두 ‘미측정’으로 표시돼요." : "시간대별 관측이 없는 시간대는 0이 아니라 ‘미측정’으로 표시해요."}</p></section>
            <section class="panel inner-panel"><div class="panel-head"><h3 class="sub-title">30일 일별 걸음 수</h3></div>${HY.charts.dailyBars({ days: d.days || [], height: 220 })}</section>
          </div>
          <section class="panel inner-panel"><div class="panel-head"><div><h3 class="sub-title">이상 탐지 상세</h3><p>활동량 감소와 기기 결측은 독립적으로 관리해요.</p></div></div>${anomaliesHTML}</section>
          <section class="panel inner-panel"><div class="panel-head"><h3 class="sub-title">보행 안정성 상세</h3></div>${stabilityHTML}</section>
          <section class="panel inner-panel">
            <div class="panel-head"><div><h3 class="sub-title">실시간 센서 원시 데이터</h3><p>모델별 확률·추론 시간·센서 시계열·보행 특징</p></div></div>
            <div id="detail-rt-panel"></div>
          </section>
          <section class="panel inner-panel" id="detail-replay-host"></section>
          <section class="panel inner-panel">${simHelpHTML()}</section>`;
        bindSourceSelect(body);
        const panel = body.querySelector("#detail-rt-panel");
        HY.renderRealtimeOperator(panel, rt);
        detailReplay = mountReplayPanel(body.querySelector("#detail-replay-host"), { defaultParticipant: detail.pid });
      }

      function bindSourceSelect(body) {
        const sel = body.querySelector("#detail-source");
        if (!sel) return;
        sel.addEventListener("change", async () => {
          detailSource = sel.value;
          await reloadDetail(false);
        });
      }

      function renderParticipant() {
        if (!detail) return;
        const entry = detail.entry;
        const p = entry.participant;
        const demo = entry.demo || {};
        main.innerHTML = `
          <div class="detail-page">
            <div class="detail-top">
              <button type="button" class="back-link" id="detail-back">${icon("arrowLeft", 16)}오늘로</button>
              <div class="detail-title-row">
                <div class="detail-person">
                  <span class="avatar avatar-elder lg">${esc(p.id)}</span>
                  <div>
                    <h2>${esc(p.display_name)} <span class="pid">${esc(p.id)}</span></h2>
                    <p>${esc(demo.label || "가상 시연")} · 기준일 ${esc(demo.through_date || "—")} · 가상 일별 데이터</p>
                  </div>
                </div>
                <div class="detail-head-right">
                  <div class="detail-pills" id="detail-head-pills">${detailHeadPills()}</div>
                  <div class="detail-head-actions">
                    <div class="segmented small" role="tablist" aria-label="상세 보기 전환">
                      <button type="button" class="seg-btn ${detailView === "summary" ? "active" : ""}" data-detail-view="summary">요약</button>
                      <button type="button" class="seg-btn ${detailView === "analysis" ? "active" : ""}" data-detail-view="analysis">상세 분석</button>
                    </div>
                    ${entry.case ? `<button type="button" class="btn btn-primary btn-sm" id="detail-open-case">${icon("folder", 15)}케이스 열기</button>` : ""}
                    <button type="button" class="btn btn-ghost btn-sm" id="detail-refresh">${icon("refresh", 15)}새로고침</button>
                  </div>
                </div>
              </div>
            </div>
            <div id="detail-tab-body"></div>
          </div>`;
        main.querySelector("#detail-back").addEventListener("click", () => HY.go("#/worker"));
        main.querySelector("#detail-refresh").addEventListener("click", () => reloadDetail(true));
        const caseBtn = main.querySelector("#detail-open-case");
        if (caseBtn) caseBtn.addEventListener("click", () => HY.go(`#/worker/cases/${encodeURIComponent(detail.pid)}`));
        HY.qsa("[data-detail-view]", main).forEach((btn) => {
          btn.addEventListener("click", () => {
            const view = btn.dataset.detailView;
            if (view === detailView) return;
            detailView = view;
            HY.go(`#/worker/participant/${encodeURIComponent(detail.pid)}${view === "analysis" ? "?view=analysis" : ""}`);
          });
        });
        renderActiveDetailView();
      }

      function renderActiveDetailView() {
        const body = main.querySelector("#detail-tab-body");
        if (!body || !detail) return;
        detailReplay = null;
        if (detailView === "analysis") renderAnalysisView(body);
        else renderSummaryView(body);
      }

      async function reloadDetail(showToast) {
        if (!detail) return;
        const pid = detail.pid;
        const source = detailSource;
        const body = main.querySelector("#detail-tab-body");
        if (body) body.innerHTML = `<div class="loading-block"><span class="spinner"></span>불러오고 있어요…</div>`;
        try {
          const data = await loadDetail(pid, source);
          if (destroyed) return;
          detail = data;
          const pills = main.querySelector("#detail-head-pills");
          if (pills) pills.innerHTML = detailHeadPills();
          renderActiveDetailView();
          if (showToast) HY.toast("최신 데이터로 새로고침했어요.", "success");
        } catch (err) {
          if (body) body.innerHTML = `<div class="panel">${HY.emptyState("alert", "데이터를 불러오지 못했어요", esc(err.message))}</div>`;
        }
      }

      async function showParticipant(pid, view, force) {
        currentPage = "participant";
        currentKey = `participant:${pid}:${view}`;
        destroyReplays();
        setActiveNav("participant");
        const validView = view === "analysis" ? "analysis" : "summary";
        const samePid = detail && detail.pid === pid;
        if (samePid && !force) {
          detailView = validView;
          HY.qsa("[data-detail-view]", main).forEach((b) => b.classList.toggle("active", b.dataset.detailView === detailView));
          renderActiveDetailView();
          return;
        }
        detailView = validView;
        detailSource = "virtual_demo_30d";
        detail = null;
        detailPid = pid;
        titleEl.textContent = "대상자 상세";
        subEl.textContent = "오늘의 변화와 먼저 확인할 내용을 살펴보세요.";
        main.innerHTML = `<div class="loading-block"><span class="spinner"></span>불러오고 있어요…</div>`;
        try {
          const data = await loadDetail(pid, detailSource);
          if (destroyed) return;
          detail = data;
          renderParticipant();
        } catch (err) {
          main.innerHTML = `<div class="panel">${HY.emptyState("alert", "대상자 정보를 불러오지 못했어요", esc(err.message))}<div class="empty-actions"><button type="button" class="btn btn-ghost" id="detail-error-back">오늘로</button></div></div>`;
          const b = main.querySelector("#detail-error-back");
          if (b) b.addEventListener("click", () => HY.go("#/worker"));
        }
      }

      /* ================================================== REPLAY PANEL */
      function mountReplayPanel(host, opts) {
        opts = opts || {};
        if (!host) return null;
        host.innerHTML = HY.replayPanelHTML();
        const panel = host.querySelector("[data-replay-panel]");
        const f = {
          participant: panel.querySelector('[data-replay-field="participant"]'),
          sim: panel.querySelector('[data-replay-field="sim"]'),
          file: panel.querySelector('[data-replay-field="file"]'),
          speed: panel.querySelector('[data-replay-field="speed"]'),
        };
        f.participant.value = opts.defaultParticipant || "B";
        const statusBox = panel.querySelector("[data-replay-status]");
        let catalog = null;
        let status = null;
        let fetching = false;
        let closed = false;
        let statusSeq = 0;

        function fillFiles() {
          const parts = (catalog && catalog.participants) || [];
          const p = parts.find((x) => String(x.participant_id) === f.sim.value);
          const files = p ? p.files : [];
          f.file.innerHTML = files.length ? files.map((name) => `<option value="${esc(name)}">${esc(name)}</option>`).join("") : '<option value="">파일 없음</option>';
        }

        async function loadCatalog() {
          try {
            catalog = await HY.api("/api/replay/catalog");
            if (closed) return;
            const parts = catalog.participants || [];
            if (!parts.length) {
              f.sim.innerHTML = '<option value="">사용 가능한 파일 없음</option>';
              f.file.innerHTML = '<option value="">파일 없음</option>';
              return;
            }
            f.sim.innerHTML = parts.map((p) => `<option value="${p.participant_id}">SIMUL 참여자 ${p.participant_id} (${p.files.length}개 파일)</option>`).join("");
            const preferred = parts.find((p) => p.participant_id === 7) || parts[0];
            f.sim.value = String(preferred.participant_id);
            fillFiles();
          } catch (err) {
            if (!closed) f.sim.innerHTML = '<option value="">목록을 불러오지 못했어요</option>';
          }
        }

        function renderStatus() {
          const st = status || { state: "idle" };
          const stateKey = st.state || "idle";
          const running = stateKey === "running";
          const paused = stateKey === "paused";
          const busy = running || paused;
          const pct = st.total_ticks ? Math.min(100, Math.round((Number(st.tick || 0) / Number(st.total_ticks)) * 100)) : 0;
          const tone = stateKey === "running" ? "ok" : stateKey === "paused" ? "warn" : stateKey === "error" ? "bad" : stateKey === "finished" ? "info" : "muted";
          statusBox.innerHTML = `
            <div class="replay-status-head">
              <span class="pill pill-${tone}">${esc(REPLAY_STATE_LABELS[stateKey] || stateKey)}</span>
              ${st.participant_id ? `<span class="replay-meta">대상자 ${esc(st.participant_id)} · ${esc(st.file || "")}</span>` : '<span class="replay-meta">재생 중인 세션이 없어요.</span>'}
            </div>
            ${busy || stateKey === "finished" || stateKey === "stopped" ? `<div class="replay-progress"><div class="replay-progress-bar" style="width:${pct}%"></div></div><div class="replay-meta-row"><span>${HY.fmtInt(st.tick || 0)} / ${HY.fmtInt(st.total_ticks || 0)}틱 (${pct}%)</span><span>재생 시각 ${HY.fmtNum(st.current_time_sec || 0, 1)}초</span><span>속도 ${HY.fmtNum(st.speed || 1, 1)}×</span><span>평가 라벨(모델 입력 아님): ${st.evaluation_label ? esc(st.evaluation_label) : "—"}</span></div>` : ""}
            ${st.last_error ? `<p class="error-text">${icon("alert", 14)}${esc(st.last_error)}</p>` : ""}`;
          HY.qsa("[data-replay-action]", panel).forEach((btn) => {
            const a = btn.dataset.replayAction;
            btn.disabled = a === "start" ? busy : a === "pause" ? !running : a === "resume" ? !paused : a === "stop" ? !busy : false;
          });
        }

        async function refreshStatus() {
          if (closed || fetching) return;
          fetching = true;
          const seq = statusSeq;
          try {
            const res = await HY.api("/api/replay/status");
            // 버튼으로 바꾼 최신 상태가 있으면 늦게 도착한 polling 응답은 무시한다.
            if (!closed && seq === statusSeq) {
              status = res;
              renderStatus();
            }
          } catch (err) {
            /* ignore polling error */
          } finally {
            fetching = false;
          }
        }

        f.sim.addEventListener("change", fillFiles);
        panel.addEventListener("click", async (ev) => {
          const btn = ev.target.closest("[data-replay-action]");
          if (!btn) return;
          const action = btn.dataset.replayAction;
          let body = {};
          if (action === "start") {
            if (!f.sim.value || !f.file.value) {
              HY.toast("SIMUL 참여자와 파일을 선택해 주세요.", "warn");
              return;
            }
            body = { participant_id: f.participant.value, simul_participant_id: Number(f.sim.value), file: f.file.value, speed: Number(f.speed.value) };
          }
          await HY.withBusy(btn, async () => {
            try {
              const res = await HY.api(`/api/replay/${action}`, { method: "POST", body });
              statusSeq += 1;
              status = res;
              renderStatus();
              if (action === "start") HY.toast(`공개 데이터 재생을 시작했어요. (대상자 ${res.participant_id})`, "success");
              else if (action === "stop") HY.toast("재생을 종료했어요.", "info");
              if (typeof opts.onStatus === "function") opts.onStatus(res);
            } catch (err) {
              HY.toast(err.message, "error");
              refreshStatus();
            }
          });
        });

        renderStatus();
        loadCatalog();
        refreshStatus();
        return {
          refreshStatus,
          destroy() {
            closed = true;
          },
        };
      }

      /* ============================================= REALTIME AI PAGE */
      function realtimeTabsHTML() {
        const parts = (dashboard && dashboard.participants) || [];
        return parts
          .map((entry) => {
            const pid = entry.participant.id;
            const rtEntry = rtEntryOf(pid);
            const rt = rtEntry ? rtEntry.realtime : null;
            const conn = rt ? HY.connectionMeta(rt.connection_status) : null;
            return `<button type="button" class="rt-tab ${pid === replayPagePid ? "active" : ""}" data-rt-pid="${esc(pid)}">
              <span class="avatar avatar-elder sm">${esc(pid)}</span>
              <span class="rt-tab-text"><strong>${esc(entry.participant.display_name)}</strong><span>${rt ? `<i class="dot dot-${conn.cls}"></i>${esc(rt.display ? rt.display.label : rt.activity_label)}` : '<i class="dot dot-muted"></i>센서 대기'}</span></span>
            </button>`;
          })
          .join("");
      }

      function renderRealtimePage() {
        if (currentPage !== "realtime") return;
        const tabs = main.querySelector("#rt-tabs");
        if (tabs) {
          tabs.innerHTML = realtimeTabsHTML();
          HY.qsa("[data-rt-pid]", tabs).forEach((btn) => btn.addEventListener("click", () => HY.go(`#/worker/realtime?participant=${encodeURIComponent(btn.dataset.rtPid)}`)));
        }
        const rtEntry = rtEntryOf(replayPagePid);
        const rt = rtEntry ? rtEntry.realtime : null;
        const display = (rt && rt.display) || {};
        const conn = rt ? HY.connectionMeta(rt.connection_status) : null;
        const tone = rt ? HY.displayTone(display.state) : "muted";
        const steps = rt && rt.steps && rt.steps.total !== null && rt.steps.total !== undefined ? rt.steps.total : null;
        const probs = display.probabilities;
        let aiHTML = "";
        if (rt) {
          if (probs && display.label_ko) {
            const p = display.label_ko === "걷기" ? probs.walking : probs.standing;
            aiHTML = `<div class="ai-result">
              <span class="ai-result-label">AI 예측</span>
              <strong>${esc(display.label_ko)}</strong>
              <div class="conf-bar"><div class="conf-fill" style="width:${(Number(p) * 100).toFixed(1)}%"></div></div>
              <span class="ai-result-sub">${esc(display.model_label || "AI 모델")} · 확신도 ${HY.fmtProb(p)}</span>
            </div>`;
          } else {
            aiHTML = `<div class="ai-result hold"><span class="ai-result-label">AI 예측</span><strong>판정 보류</strong><span class="ai-result-sub">${esc(display.label || rt.activity_label || "확인 중")}</span></div>`;
          }
        }
        const feet = main.querySelector("#rt-feet");
        if (feet) feet.innerHTML = footPressureHTML(rt);
        const stateBox = main.querySelector("#rt-state");
        if (stateBox) {
          stateBox.className = `rt-state tone-${tone}`;
          stateBox.innerHTML = rt
            ? `<div class="rt-state-main"><span class="rt-state-ico">${icon(display.state === "walking" ? "footsteps" : display.state === "standing" ? "user" : "clock", 26)}</span><div><span class="rt-state-kicker">현재 활동 상태</span><strong>${esc(display.label || rt.activity_label || "확인 중")}</strong></div></div>
               <div class="rt-state-side"><div><span>누적 걸음</span><strong>${steps !== null ? `${HY.fmtInt(steps)}걸음` : "미측정"}</strong></div><div><span>연결</span><strong>${esc(rt.connection_label || conn.label)}</strong></div></div>`
            : `<div class="rt-state-main"><span class="rt-state-ico">${icon("radio", 26)}</span><div><span class="rt-state-kicker">현재 활동 상태</span><strong>센서 데이터를 기다리고 있어요</strong></div></div>`;
        }
        const aiBox = main.querySelector("#rt-ai");
        if (aiBox) aiBox.innerHTML = aiHTML || `<div class="ai-result hold"><span class="ai-result-label">AI 예측</span><strong>대기 중</strong><span class="ai-result-sub">센서 데이터가 들어오면 분석 결과가 표시돼요</span></div>`;
        const sourceBox = main.querySelector("#rt-source");
        if (sourceBox) {
          sourceBox.innerHTML = rt
            ? `${HY.sourceBadge(rt.source, rt.source_label)}<span class="source-note">${esc(rt.source_note || "")}</span>`
            : `<span class="badge badge-soft">실시간 세션 없음</span>`;
        }
        const charts = main.querySelector("#rt-charts");
        if (charts) {
          const imu = (rt && rt.imu_series) || {};
          const mag = (p) => Math.sqrt(Number(p.ax || 0) ** 2 + Number(p.ay || 0) ** 2 + Number(p.az || 0) ** 2);
          const gmag = (p) => Math.sqrt(Number(p.gx || 0) ** 2 + Number(p.gy || 0) ** 2 + Number(p.gz || 0) ** 2);
          const pts = (list, fn) => (list || []).filter((p) => p && p.rel_ms !== null && p.rel_ms !== undefined).map((p) => ({ x: Number(p.rel_ms) / 1000, y: fn(p) }));
          const accel = [
            { name: "왼발", color: "#0E9F8E", points: pts(imu.left, mag) },
            { name: "오른발", color: "#F08A24", points: pts(imu.right, mag) },
          ].filter((s) => s.points.length);
          const gyro = [
            { name: "왼발", color: "#3B82C4", points: pts(imu.left, gmag) },
            { name: "오른발", color: "#7C6BD6", points: pts(imu.right, gmag) },
          ].filter((s) => s.points.length);
          charts.innerHTML = `
            <div class="chart-card">
              <div class="chart-head"><h3>가속도 크기 시계열</h3><span class="chart-unit">m/s² · 최근 60샘플</span></div>
              ${accel.length ? `${HY.charts.multiLine({ series: accel, height: 180, width: 460, yMin: 0, xUnit: "s", label: "가속도 크기 시계열" })}<div class="chart-legend">${accel.map((s) => `<span class="legend-item"><i style="background:${s.color}"></i>${s.name}</span>`).join("")}</div>` : `<div class="chart-empty">가속도 데이터를 기다리고 있어요.</div>`}
            </div>
            <div class="chart-card">
              <div class="chart-head"><h3>각속도 크기 시계열</h3><span class="chart-unit">rad/s · 최근 60샘플</span></div>
              ${gyro.length ? `${HY.charts.multiLine({ series: gyro, height: 180, width: 460, yMin: 0, xUnit: "s", label: "각속도 크기 시계열" })}<div class="chart-legend">${gyro.map((s) => `<span class="legend-item"><i style="background:${s.color}"></i>${s.name}</span>`).join("")}</div>` : `<div class="chart-empty">각속도 데이터를 기다리고 있어요.</div>`}
            </div>`;
        }
        const tech = main.querySelector("#rt-tech-panel");
        if (tech) HY.renderRealtimeOperator(tech, rt, { slot: "operator" });
        if (activeReplay) activeReplay.refreshStatus();
      }

      async function showRealtime(route) {
        currentPage = "realtime";
        currentKey = "realtime";
        detail = null;
        caseState = null;
        destroyReplays();
        setActiveNav("realtime");
        titleEl.textContent = "실시간 AI 분석";
        subEl.textContent = "시연 관리 · 슬리퍼 압력과 AI 분석을 실시간으로 확인해요.";
        replayPagePid = (route.params && route.params.participant) || replayPagePid || "B";
        try {
          await ensureDashboard(false);
        } catch (err) {
          /* optional */
        }
        if (destroyed) return;
        main.innerHTML = `
          <div class="rt-page">
            <div class="rt-tabs" id="rt-tabs"></div>
            <div class="rt-grid">
              <section class="panel rt-main-card">
                <div class="panel-head"><div><h3>슬리퍼 압력</h3><p>뒤꿈치와 엄지 쪽 발볼, 실제 부착된 센서 4곳</p></div><div id="rt-source" class="rt-source"></div></div>
                <div id="rt-feet"></div>
                <div id="rt-state" class="rt-state"></div>
                <div id="rt-ai"></div>
              </section>
              <div class="rt-side-col">
                <section class="panel">
                  <div class="panel-head"><div><h3>실시간 센서 그래프</h3><p>최근 2초 · 50Hz</p></div></div>
                  <div id="rt-charts" class="rt-charts"></div>
                </section>
              </div>
            </div>
            <section class="panel">
              <details class="tech-details">
                <summary>${icon("sliders", 16)}모델별 상세 비교 및 기술 정보</summary>
                <div class="tech-details-body" id="rt-tech-panel"></div>
              </details>
            </section>
            <section class="panel" id="replay-panel-host"></section>
            <section class="panel">${simHelpHTML()}</section>
          </div>`;
        renderRealtimePage();
        activeReplay = mountReplayPanel(main.querySelector("#replay-panel-host"), { defaultParticipant: replayPagePid });
      }

      /* ====================================================== FALL PAGE */
      function fallEventKey(ev) {
        if (!ev) return "none";
        return `${ev.event_id}|${ev.status}|${ev.acknowledged_at || ""}|${ev.completed_at || ""}|${ev.handoff_reason || ""}|${ev.elder_response ? ev.elder_response.responded_at : ""}|${ev.guardian_response ? ev.guardian_response.responded_at : ""}`;
      }

      function renderFallEventPanel() {
        const box = main.querySelector("#fall-event-panel");
        if (!box) return;
        const ev = fallDetail;
        if (!ev) {
          box.innerHTML = HY.emptyState("shield", "진행 중인 가상 낙상 시연이 없어요", "왼쪽에서 참여자를 고르고 <b>가상 낙상 의심 상황 발생</b>을 누르면 어르신 화면에 안부 확인 카드가 나타나요.");
          return;
        }
        const status = ev.status;
        const remain = ev.remaining_response_seconds !== null && ev.remaining_response_seconds !== undefined ? Math.max(0, Math.ceil(ev.remaining_response_seconds)) : null;
        const tone = status === "completed" || status === "elder_ok" ? "ok" : status === "social_worker_acknowledged" ? "info" : status === "handed_to_social_worker" ? "warn" : "bad";
        const elderResp = ev.elder_response;
        const guardResp = ev.guardian_response;
        const actions = [];
        if (status === "handed_to_social_worker") {
          actions.push(`<button type="button" class="btn btn-primary" data-fall-action="acknowledge">${icon("checkCircle", 17)}접수하기</button>`);
          actions.push(`<button type="button" class="btn btn-ghost" data-fall-action="complete">${icon("check", 17)}처리 완료</button>`);
        } else if (status === "social_worker_acknowledged" || status === "elder_ok") {
          actions.push(`<button type="button" class="btn btn-primary" data-fall-action="complete">${icon("check", 17)}처리 완료</button>`);
        } else if (status === "awaiting_elder_check" || status === "awaiting_guardian_check") {
          actions.push(`<button type="button" class="btn btn-ghost" data-fall-action="handoff">${icon("phone", 17)}담당 복지사에게 직접 인계</button>`);
        }
        if (status !== "completed") actions.push(`<button type="button" class="btn btn-danger-soft" data-fall-action="reset">${icon("refresh", 17)}시연 종료·다음 준비</button>`);
        else actions.push(`<button type="button" class="btn btn-primary" data-fall-action="reset">${icon("refresh", 17)}다음 시연 준비</button>`);
        const history = ev.history || [];
        box.innerHTML = `
          <div class="fall-event-head">
            <div>
              <div class="fall-event-title"><h3>${esc(ev.status_label || HY.FALL_STATUS_LABELS[status] || status)}</h3><span class="badge badge-demo">가상 시연 · 실제 낙상 감지 아님</span></div>
              <p class="fall-event-sub">참여자 ${esc(ev.participant_id)} · 발생 ${esc(HY.fmtDateTime(ev.occurred_at))}</p>
            </div>
            ${remain !== null ? `<div class="fall-countdown"><span>남은 응답 시간</span><strong>${remain}초</strong></div>` : ""}
          </div>
          ${HY.stepsHTML(HY.fallStepStates(ev), "steps-wide")}
          <div class="fall-detail-grid">
            <div><span>현재 상태</span><strong>${esc(ev.status_label || status)}</strong></div>
            <div><span>본인 응답</span><strong>${elderResp ? esc(HY.ELDER_RESPONSE_LABELS[elderResp.response_type] || elderResp.response_type) : "아직 없음"}</strong><em>${elderResp ? esc(HY.fmtShortDateTime(elderResp.responded_at)) : ""}</em></div>
            <div><span>보호자 응답</span><strong>${guardResp ? esc(HY.GUARDIAN_RESPONSE_LABELS[guardResp.response_type] || guardResp.response_type) : "아직 없음"}</strong><em>${guardResp ? esc(HY.fmtShortDateTime(guardResp.responded_at)) : ""}</em></div>
            <div><span>인계 사유</span><strong>${ev.handoff_reason ? esc(HY.FALL_HANDOFF_LABELS[ev.handoff_reason] || ev.handoff_reason) : "—"}</strong><em>${ev.handed_off_at ? esc(HY.fmtShortDateTime(ev.handed_off_at)) : ""}</em></div>
            <div><span>담당자 접수</span><strong>${ev.acknowledged_at ? "접수 완료" : "미접수"}</strong><em>${ev.acknowledged_at ? esc(HY.fmtShortDateTime(ev.acknowledged_at)) : ""}</em></div>
            <div><span>처리 완료</span><strong>${ev.completed_at ? esc(HY.FALL_RESOLUTION_LABELS[ev.resolution] || ev.resolution || "완료") : "미완료"}</strong><em>${ev.completed_at ? esc(HY.fmtShortDateTime(ev.completed_at)) : ""}</em></div>
          </div>
          ${elderResp && elderResp.message ? `<p class="fall-msg">본인 메모: “${esc(elderResp.message)}”</p>` : ""}
          ${guardResp && guardResp.message ? `<p class="fall-msg">보호자 메모: “${esc(guardResp.message)}”</p>` : ""}
          <div class="fall-actions-row">${actions.join("")}</div>
          <div class="fall-history">
            <h3 class="sub-title">처리 이력</h3>
            ${
              history.length
                ? `<ol class="timeline">${history
                    .map((h) => `<li class="timeline-item"><span class="timeline-dot"></span><div class="timeline-body"><div class="timeline-head"><strong>${esc(h.status_label || HY.FALL_STATUS_LABELS[h.status] || h.status)}</strong><span>${esc(HY.fmtTime(h.at))}</span></div><p>${esc(HY.fallEventLabel(h.event_type))}${h.actor_account_id ? ` · ${esc(h.actor_account_id)}` : ""}</p></div></li>`)
                    .join("")}</ol>`
                : `<p class="muted-text">이력이 없어요.</p>`
            }
          </div>`;
        HY.qsa("[data-fall-action]", box).forEach((btn) => btn.addEventListener("click", () => handleFallAction(btn.dataset.fallAction, btn)));
      }

      function renderFallSide() {
        const box = main.querySelector("#fall-side-status");
        if (!box) return;
        const parts = (rtData && rtData.participants) || [];
        box.innerHTML = `<ul class="fall-side-list">${parts
          .map((p) => {
            const f = p.fall_event;
            return `<li class="fall-side-item ${f ? "active" : ""}"><span class="fall-side-name"><span class="avatar avatar-elder sm">${esc(p.participant_id)}</span>${esc(p.display_name)}</span><span class="fall-side-state">${f ? `${esc(f.status_label || f.status)}${f.remaining_response_seconds !== null && f.remaining_response_seconds !== undefined ? ` · ${Math.max(0, Math.ceil(f.remaining_response_seconds))}초` : ""}` : "정상 상태"}</span></li>`;
          })
          .join("")}</ul>`;
      }

      function renderFallPage() {
        if (currentPage !== "fall" || !main.querySelector("#fall-event-panel")) return;
        renderFallEventPanel();
        renderFallSide();
        const sel = main.querySelector("#fall-participant-select");
        if (sel) sel.value = fallPid;
        const triggerBtn = main.querySelector("#fall-trigger");
        if (triggerBtn) {
          const ev = fallDetail;
          const active = ev && ev.is_active !== false && ev.status !== "completed" && ev.status !== "elder_ok";
          triggerBtn.disabled = !!active;
          triggerBtn.innerHTML = active ? `${icon("siren", 17)}이미 시연이 진행 중이에요` : `${icon("siren", 17)}가상 낙상 의심 상황 발생`;
        }
      }

      async function fetchFallDetail(eventId) {
        if (!eventId) {
          fallDetail = null;
          fallLastKey = "none";
          renderFallPage();
          return;
        }
        try {
          const ev = await HY.api(`/api/fall-events/${encodeURIComponent(eventId)}`);
          if (destroyed) return;
          if (ev && ev.is_active === false) {
            fallDetail = null;
            fallLastKey = "none";
          } else {
            fallDetail = ev;
            fallLastKey = fallEventKey(ev);
          }
          renderFallPage();
        } catch (err) {
          if (err.status !== 401) HY.toast(err.message, "error");
        }
      }

      async function loadFallCurrent(pid) {
        try {
          const cur = await HY.api(`/api/fall-events/current?participant_id=${encodeURIComponent(pid)}`);
          if (destroyed) return;
          if (cur && cur.event_id) {
            fallDetail = cur;
            fallLastKey = fallEventKey(cur);
          } else {
            fallDetail = null;
            fallLastKey = "none";
          }
          renderFallPage();
        } catch (err) {
          if (err.status !== 401) HY.toast(err.message, "error");
        }
      }

      async function handleFallAction(action, btn) {
        const ev = fallDetail;
        if (action === "reset") {
          await HY.withBusy(btn, async () => {
            try {
              await HY.api("/api/fall-events/reset", { method: "POST", body: { participant_id: fallPid } });
              fallDetail = null;
              fallLastKey = "none";
              HY.toast("시연을 종료하고 다음 시연을 준비했어요.", "success");
              renderFallPage();
              refreshDashboard(true);
            } catch (err) {
              HY.toast(err.message, "error");
            }
          });
          return;
        }
        if (!ev || !ev.event_id) return;
        if (action === "handoff") {
          const ok = await HY.confirm({ title: "담당 복지사에게 직접 인계할까요?", body: "<p>응답 대기 중인 가상 낙상 시연을 바로 복지사 인계 단계로 넘겨요. (시연용)</p>", confirmLabel: "직접 인계" });
          if (!ok) return;
        }
        await HY.withBusy(btn, async () => {
          try {
            let res;
            if (action === "acknowledge") res = await HY.api(`/api/fall-events/${encodeURIComponent(ev.event_id)}/acknowledge`, { method: "POST", body: {} });
            else if (action === "complete") res = await HY.api(`/api/fall-events/${encodeURIComponent(ev.event_id)}/complete`, { method: "POST", body: {} });
            else if (action === "handoff") res = await HY.api(`/api/fall-events/${encodeURIComponent(ev.event_id)}/handoff`, { method: "POST", body: { reason: "manual_social_worker_handoff" } });
            if (res) {
              fallDetail = res;
              fallLastKey = fallEventKey(res);
              renderFallPage();
              HY.toast(action === "acknowledge" ? "인계를 접수했어요." : action === "complete" ? "처리를 완료했어요." : "담당 복지사에게 인계했어요.", "success");
              refreshDashboard(true);
            }
          } catch (err) {
            HY.toast(err.message, "error");
            if (ev.event_id) fetchFallDetail(ev.event_id);
          }
        });
      }

      async function showFall(route) {
        currentPage = "fall";
        currentKey = "fall";
        detail = null;
        caseState = null;
        destroyReplays();
        setActiveNav("fall");
        titleEl.textContent = "가상 낙상 시연";
        subEl.textContent = "시연 관리 · 가상 낙상 의심 상황을 발생시켜 세 화면의 상태 변화를 확인해요.";
        fallPid = (route.params && route.params.participant) || fallPid || "A";
        main.innerHTML = `
          <div class="fall-page">
            <div class="demo-notice">
              <span class="demo-notice-ico">${icon("info", 20)}</span>
              <div><strong>가상 시연 전용 화면이에요</strong><p>실제 낙상 감지 모델이 아니며 실제 전화·문자·푸시·119 신고를 실행하지 않아요. 시연용 타이머(본인 15초·보호자 20초 기준)로 동작해요.</p></div>
            </div>
            <div class="fall-layout">
              <div class="fall-col-main">
                <section class="panel">
                  <div class="fall-controls">
                    <label class="field-inline"><span>대상자</span><select id="fall-participant-select" class="input"><option value="A">참여자 A (기본)</option><option value="B">참여자 B</option><option value="C">참여자 C</option></select></label>
                    <button type="button" class="btn btn-danger" id="fall-trigger">${icon("siren", 17)}가상 낙상 의심 상황 발생</button>
                  </div>
                </section>
                <section class="panel">
                  <div class="panel-head"><div><h3>현재 시연 이벤트</h3><p>1초마다 서버 상태를 반영해요.</p></div></div>
                  <div id="fall-event-panel"></div>
                </section>
              </div>
              <aside class="fall-col-side">
                <section class="panel"><div class="panel-head"><h3>참여자별 시연 상태</h3></div><div id="fall-side-status"></div></section>
                <section class="panel">
                  <div class="panel-head"><h3>세 화면에서 함께 보기</h3></div>
                  <ol class="guide-list">
                    <li><strong>어르신 화면</strong> — 다른 브라우저나 시크릿 창에서 <code>elder_a</code>로 로그인하면 안부 확인 카드가 나타나요.</li>
                    <li><strong>보호자 화면</strong> — <code>guardian_a</code>로 로그인하면 본인 응답 시간 초과 후 확인 요청이 나타나요.</li>
                    <li><strong>복지사 화면</strong> — 이 화면에서 인계된 이벤트를 접수하고 처리 완료해요.</li>
                  </ol>
                </section>
              </aside>
            </div>
          </div>`;
        const sel = main.querySelector("#fall-participant-select");
        sel.value = fallPid;
        sel.addEventListener("change", () => {
          fallPid = sel.value;
          fallDetail = null;
          fallLastKey = null;
          renderFallPage();
          loadFallCurrent(fallPid);
        });
        main.querySelector("#fall-trigger").addEventListener("click", async (ev) => {
          const btn = ev.currentTarget;
          await HY.withBusy(btn, async () => {
            try {
              const res = await HY.api("/api/fall-events", { method: "POST", body: { participant_id: fallPid } });
              fallDetail = res;
              fallLastKey = fallEventKey(res);
              HY.toast(res.duplicate ? "이미 진행 중인 시연이 있어 기존 이벤트를 표시해요." : `참여자 ${fallPid} 가상 낙상 의심 시연을 시작했어요.`, res.duplicate ? "info" : "success");
              renderFallPage();
              refreshDashboard(true);
            } catch (err) {
              HY.toast(err.message, "error");
            }
          });
        });
        renderFallPage();
        renderFallSide();
        await loadFallCurrent(fallPid);
      }

      /* ========================================================== UPDATE */
      async function update(route) {
        const page = (route.params && route.params.page) || "today";
        if (page === "today") {
          if (currentPage !== "today") await showToday();
          return;
        }
        if (page === "trends") {
          if (currentPage !== "trends") await showTrends();
          return;
        }
        if (page === "cases") {
          if (currentPage !== "cases") await showCases();
          return;
        }
        if (page === "case") {
          const pid = route.params.participantId;
          if (currentPage !== "case" || !caseState || caseState.pid !== pid) await showCase(pid);
          return;
        }
        if (page === "participant") {
          const pid = route.params.participantId;
          const view = route.params.view === "analysis" ? "analysis" : "summary";
          await showParticipant(pid, view);
          return;
        }
        if (page === "realtime") {
          const pid = (route.params && route.params.participant) || replayPagePid || "B";
          if (currentPage !== "realtime") await showRealtime(route);
          else if (pid !== replayPagePid) {
            replayPagePid = pid;
            if (activeReplay) {
              activeReplay.destroy();
              activeReplay = null;
            }
            renderRealtimePage();
            activeReplay = mountReplayPanel(main.querySelector("#replay-panel-host"), { defaultParticipant: replayPagePid });
          }
          return;
        }
        if (page === "fall") {
          const pid = (route.params && route.params.participant) || fallPid || "A";
          if (currentPage !== "fall" || pid !== fallPid) {
            fallPid = pid;
            await showFall(route);
          }
          return;
        }
        await showToday();
      }

      /* ======================================================== REALTIME */
      let todaySig = "";
      function onRealtime(data) {
        if (destroyed || !data) return;
        rtData = data;
        if (currentPage === "today") {
          const sig = todaySignature();
          if (sig !== todaySig) {
            todaySig = sig;
            renderToday();
          }
          const rtCaseSig = (data.participants || []).map((p) => `${p.participant_id}:${p.daily && p.daily.case ? p.daily.case.status : ""}:${p.daily && p.daily.guardian_response ? p.daily.guardian_response.response_type : ""}`).join("|");
          const dashCaseSig = ((dashboard && dashboard.participants) || []).map((p) => `${p.participant.id}:${p.case ? p.case.status : ""}:${p.guardian_response ? p.guardian_response.response_type : ""}`).join("|");
          if (rtCaseSig !== dashCaseSig) refreshDashboard(true);
          return;
        }
        if (currentPage === "trends") {
          const rtCaseSig = (data.participants || []).map((p) => `${p.participant_id}:${p.daily && p.daily.today ? p.daily.today.steps : ""}:${p.daily && p.daily.today ? p.daily.today.activity_signal : ""}`).join("|");
          const dashSig = ((dashboard && dashboard.participants) || []).map((p) => `${p.participant.id}:${p.today ? p.today.steps : ""}:${p.today ? p.today.activity_signal : ""}`).join("|");
          if (rtCaseSig !== dashSig) refreshDashboard(true);
          return;
        }
        if (currentPage === "cases") {
          const rtCaseSig = (data.participants || []).map((p) => `${p.participant_id}:${p.daily && p.daily.case ? p.daily.case.status : ""}:${p.daily && p.daily.guardian_response ? p.daily.guardian_response.response_type : ""}`).join("|");
          const dashCaseSig = ((dashboard && dashboard.participants) || []).map((p) => `${p.participant.id}:${p.case ? p.case.status : ""}:${p.guardian_response ? p.guardian_response.response_type : ""}`).join("|");
          if (rtCaseSig !== dashCaseSig) refreshDashboard(true);
          return;
        }
        if (currentPage === "case" && caseState) {
          const rtEntry = rtEntryOf(caseState.pid);
          const rtCase = rtEntry && rtEntry.daily ? rtEntry.daily.case : null;
          const curCase = caseState.cd && caseState.cd.case;
          if (rtCase && curCase && rtCase.status !== curCase.status) {
            if (caseDraftDirty()) {
              const banner = main.querySelector("#case-stale-banner");
              if (banner) banner.hidden = false;
            } else {
              refreshCase({ rerender: true, force: true });
            }
          }
          return;
        }
        if (currentPage === "participant" && detail) {
          const pills = main.querySelector("#detail-head-pills");
          if (pills) pills.innerHTML = detailHeadPills();
          if (detailView === "analysis") {
            const panel = main.querySelector("#detail-rt-panel");
            if (panel) {
              const rtEntry = rtEntryOf(detail.pid);
              HY.renderRealtimeOperator(panel, rtEntry ? rtEntry.realtime : null);
            }
            if (detailReplay) detailReplay.refreshStatus();
          }
          return;
        }
        if (currentPage === "realtime") {
          renderRealtimePage();
          return;
        }
        if (currentPage === "fall") {
          const rtEntry = rtEntryOf(fallPid);
          const ev = rtEntry ? rtEntry.fall_event : null;
          if (ev) {
            const key = fallEventKey(ev);
            if (key !== fallLastKey && !fallFetching) {
              fallFetching = true;
              fetchFallDetail(ev.event_id).finally(() => {
                fallFetching = false;
              });
            } else if (fallDetail && fallDetail.event_id === ev.event_id) {
              fallDetail = Object.assign({}, fallDetail, { remaining_response_seconds: ev.remaining_response_seconds, status: ev.status, status_label: ev.status_label });
              renderFallEventPanel();
            }
          } else if (fallDetail && !fallFetching) {
            fallFetching = true;
            fetchFallDetail(fallDetail.event_id).finally(() => {
              fallFetching = false;
            });
          }
          renderFallSide();
        }
      }

      await update(route);
      if (rtData) onRealtime(rtData);

      return {
        onRealtime,
        update,
        destroy() {
          destroyed = true;
          destroyReplays();
        },
      };
    },
  };
})();
