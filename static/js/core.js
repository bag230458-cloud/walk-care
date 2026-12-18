/* 효자신 — 공통 코어 (상태·API·포맷·아이콘·토스트·모달·공통 문구) */
(function () {
  "use strict";

  const HY = (window.HY = window.HY || {});
  HY.views = HY.views || {};

  HY.state = {
    account: null,
    demo: null,
    accounts: [],
    route: { name: "login", params: {} },
    rt: null,
    rtAt: 0,
    rtError: null,
    polling: false,
    pollTimer: null,
    view: null,
    replayStatus: null,
    lastFall: null,
    booted: false,
  };

  /* ------------------------------------------------------------ escaping */
  const ESC_MAP = { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" };
  HY.esc = function (value) {
    if (value === null || value === undefined) return "";
    return String(value).replace(/[&<>"']/g, (ch) => ESC_MAP[ch]);
  };
  const esc = HY.esc;

  HY.attr = function (value) {
    return esc(value).replace(/\n/g, " ");
  };

  /* ----------------------------------------------------------- formatting */
  HY.fmtInt = function (value) {
    if (value === null || value === undefined || value === "" || Number.isNaN(Number(value))) return "—";
    return Math.round(Number(value)).toLocaleString("ko-KR");
  };

  HY.fmtNum = function (value, digits) {
    if (value === null || value === undefined || value === "" || Number.isNaN(Number(value))) return "—";
    const d = digits === undefined ? 2 : digits;
    return Number(value).toLocaleString("ko-KR", { maximumFractionDigits: d, minimumFractionDigits: 0 });
  };

  HY.fmtPct = function (value, digits) {
    if (value === null || value === undefined || Number.isNaN(Number(value))) return "—";
    const d = digits === undefined ? 1 : digits;
    const n = Number(value);
    return `${n > 0 ? "+" : ""}${n.toFixed(d)}%`;
  };

  HY.fmtDecrease = function (value) {
    if (value === null || value === undefined || Number.isNaN(Number(value))) return "—";
    const n = Number(value);
    if (n > 0) return `${n.toFixed(1)}% 감소`;
    if (n < 0) return `${Math.abs(n).toFixed(1)}% 증가`;
    return "평소와 같음";
  };

  HY.fmtProb = function (value) {
    if (value === null || value === undefined || Number.isNaN(Number(value))) return "—";
    return `${(Number(value) * 100).toFixed(1)}%`;
  };

  HY.fmtMs = function (value, digits) {
    if (value === null || value === undefined || Number.isNaN(Number(value))) return "—";
    return `${Number(value).toFixed(digits === undefined ? 2 : digits)}ms`;
  };

  function toDate(value) {
    if (!value) return null;
    if (value instanceof Date) return value;
    const d = new Date(value);
    return Number.isNaN(d.getTime()) ? null : d;
  }
  HY.toDate = toDate;

  HY.fmtTime = function (value) {
    const d = toDate(value);
    if (!d) return "—";
    return d.toLocaleTimeString("ko-KR", { hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: false });
  };

  HY.fmtHM = function (value) {
    const d = toDate(value);
    if (!d) return "—";
    return d.toLocaleTimeString("ko-KR", { hour: "2-digit", minute: "2-digit", hour12: false });
  };

  HY.fmtDate = function (value) {
    if (!value) return "—";
    if (typeof value === "string" && /^\d{4}-\d{2}-\d{2}$/.test(value)) {
      const parts = value.split("-");
      return `${Number(parts[1])}월 ${Number(parts[2])}일`;
    }
    const d = toDate(value);
    if (!d) return String(value);
    return d.toLocaleDateString("ko-KR", { month: "long", day: "numeric" });
  };

  HY.fmtDateFull = function (value) {
    if (!value) return "—";
    if (typeof value === "string" && /^\d{4}-\d{2}-\d{2}$/.test(value)) {
      const parts = value.split("-");
      return `${parts[0]}년 ${Number(parts[1])}월 ${Number(parts[2])}일`;
    }
    const d = toDate(value);
    if (!d) return String(value);
    return d.toLocaleDateString("ko-KR", { year: "numeric", month: "long", day: "numeric" });
  };

  HY.fmtDateTime = function (value) {
    const d = toDate(value);
    if (!d) return "—";
    return d.toLocaleString("ko-KR", { month: "long", day: "numeric", hour: "2-digit", minute: "2-digit", hour12: false });
  };

  HY.fmtShortDateTime = function (value) {
    const d = toDate(value);
    if (!d) return "—";
    return d.toLocaleString("ko-KR", { month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit", hour12: false });
  };

  HY.fmtWeekday = function (value) {
    const d = toDate(value);
    if (!d) return "";
    return d.toLocaleDateString("ko-KR", { weekday: "short" });
  };

  HY.relativeTime = function (value) {
    const d = toDate(value);
    if (!d) return "—";
    const diff = Math.max(0, Math.round((Date.now() - d.getTime()) / 1000));
    if (diff < 5) return "방금 전";
    if (diff < 60) return `${diff}초 전`;
    if (diff < 3600) return `${Math.floor(diff / 60)}분 전`;
    if (diff < 86400) return `${Math.floor(diff / 3600)}시간 전`;
    return HY.fmtDateTime(value);
  };

  HY.todayISO = function () {
    const d = new Date();
    const y = d.getFullYear();
    const m = String(d.getMonth() + 1).padStart(2, "0");
    const day = String(d.getDate()).padStart(2, "0");
    return `${y}-${m}-${day}`;
  };

  /* ---------------------------------------------------------------- icons */
  /* 선 아이콘(기본)은 24x24 stroke, 채움 아이콘은 {fill: "..."} 로 정의한다. */
  const ICONS = {
    logo: {
      fill: '<ellipse cx="8.1" cy="8.9" rx="2.55" ry="4.15" transform="rotate(-9 8.1 8.9)"/><ellipse cx="8.9" cy="16.3" rx="1.85" ry="2.05"/><ellipse cx="15.9" cy="8.9" rx="2.55" ry="4.15" transform="rotate(9 15.9 8.9)"/><ellipse cx="15.1" cy="16.3" rx="1.85" ry="2.05"/>',
    },
    smile: '<circle cx="12" cy="12" r="9"/><path d="M8.2 14.2c.9 1.5 2.2 2.3 3.8 2.3s2.9-.8 3.8-2.3"/><path d="M9 9.6h.01"/><path d="M15 9.6h.01"/>',
    pill: '<path d="M10.5 3.5l10 10a3.54 3.54 0 0 1-5 5l-10-10a3.54 3.54 0 0 1 5-5z"/><path d="M8 8l8 8"/>',
    meal: '<path d="M3.5 12.5h17a8.5 8.5 0 0 1-17 0z"/><path d="M8.5 8.5c0-1.4 1.2-1.7 1.2-3.2"/><path d="M12 8.5c0-1.4 1.2-1.7 1.2-3.2"/><path d="M15.5 8.5c0-1.4 1.2-1.7 1.2-3.2"/><path d="M8 21h8"/>',
    moon: '<path d="M20.5 13.2A8.6 8.6 0 1 1 10.8 3.5a6.8 6.8 0 0 0 9.7 9.7z"/>',
    lonely: '<path d="M20.8 5.6a5 5 0 0 0-7.1 0L12 7.3l-1.7-1.7a5 5 0 1 0-7.1 7.1L12 21l8.8-8.3a5 5 0 0 0 0-7.1z"/>',
    hospital: '<path d="M4 21V8.5L12 4l8 4.5V21"/><path d="M2.5 21h19"/><path d="M9.5 21v-5h5v5"/><path d="M12 9v4"/><path d="M10 11h4"/>',
    activity: '<path d="M3 12h4l2.5-7 4 14 2.5-7H21"/>',
    pulse: '<path d="M2 12h4l2-5 4 10 2-5h8"/>',
    heart: '<path d="M20.8 5.6a5 5 0 0 0-7.1 0L12 7.3l-1.7-1.7a5 5 0 1 0-7.1 7.1L12 21l8.8-8.3a5 5 0 0 0 0-7.1z"/>',
    shield: '<path d="M12 3l8 3v6c0 5-3.5 8-8 9-4.5-1-8-4-8-9V6z"/><path d="M9 12l2 2 4-4"/>',
    bell: '<path d="M18 8a6 6 0 1 0-12 0c0 7-3 7-3 9h18c0-2-3-2-3-9"/><path d="M10.3 21a2 2 0 0 0 3.4 0"/>',
    phone: '<path d="M22 16.9v3a2 2 0 0 1-2.2 2 19.8 19.8 0 0 1-8.6-3.1 19.5 19.5 0 0 1-6-6A19.8 19.8 0 0 1 2.1 4.2 2 2 0 0 1 4.1 2h3a2 2 0 0 1 2 1.7c.1 1 .4 2 .7 2.9a2 2 0 0 1-.5 2.1L8.1 9.9a16 16 0 0 0 6 6l1.2-1.2a2 2 0 0 1 2.1-.5c.9.3 1.9.6 2.9.7a2 2 0 0 1 1.7 2z"/>',
    search: '<circle cx="11" cy="11" r="7"/><path d="M21 21l-4.3-4.3"/>',
    check: '<path d="M20 6L9 17l-5-5"/>',
    checkCircle: '<circle cx="12" cy="12" r="9"/><path d="M8.5 12.5l2.5 2.5 4.5-5"/>',
    alert: '<path d="M10.3 3.9L1.8 18a2 2 0 0 0 1.7 3h17a2 2 0 0 0 1.7-3L13.7 3.9a2 2 0 0 0-3.4 0z"/><path d="M12 9v4"/><path d="M12 17h.01"/>',
    wifi: '<path d="M5 12.5a10 10 0 0 1 14 0"/><path d="M8.5 16a5 5 0 0 1 7 0"/><path d="M12 19.5h.01"/><path d="M1.5 9a15 15 0 0 1 21 0"/>',
    wifiOff: '<path d="M1.5 9a15 15 0 0 1 4.2-2.7"/><path d="M10 5.3a15 15 0 0 1 12.5 3.7"/><path d="M5 12.5a10 10 0 0 1 3.5-2.3"/><path d="M14 10.3a10 10 0 0 1 5 2.2"/><path d="M8.5 16a5 5 0 0 1 7 0"/><path d="M12 19.5h.01"/><path d="M2 2l20 20"/>',
    user: '<circle cx="12" cy="8" r="4"/><path d="M4 21c0-4 3.6-6.5 8-6.5s8 2.5 8 6.5"/>',
    users: '<circle cx="9" cy="8" r="3.5"/><path d="M2.5 20c0-3.5 2.9-5.5 6.5-5.5s6.5 2 6.5 5.5"/><path d="M16 5.2a3.5 3.5 0 0 1 0 6.6"/><path d="M18.5 14.8c1.9.8 3 2.4 3 4.7"/>',
    logout: '<path d="M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4"/><path d="M16 17l5-5-5-5"/><path d="M21 12H9"/>',
    chevronRight: '<path d="M9 18l6-6-6-6"/>',
    chevronLeft: '<path d="M15 18l-6-6 6-6"/>',
    chevronDown: '<path d="M6 9l6 6 6-6"/>',
    arrowLeft: '<path d="M19 12H5"/><path d="M12 19l-7-7 7-7"/>',
    arrowRight: '<path d="M5 12h14"/><path d="M12 5l7 7-7 7"/>',
    refresh: '<path d="M21 12a9 9 0 1 1-2.6-6.4"/><path d="M21 3v6h-6"/>',
    play: '<path d="M7 4l13 8-13 8z"/>',
    pause: '<path d="M8 4v16"/><path d="M16 4v16"/>',
    stop: '<rect x="5" y="5" width="14" height="14" rx="2"/>',
    clock: '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3.5 2"/>',
    calendar: '<rect x="3" y="5" width="18" height="16" rx="3"/><path d="M8 3v4"/><path d="M16 3v4"/><path d="M3 10h18"/>',
    file: '<path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z"/><path d="M14 3v5h5"/><path d="M9 13h6"/><path d="M9 17h6"/>',
    chat: '<path d="M21 11.5a8.4 8.4 0 0 1-8.5 8.5H8l-5 3 1.5-5.5A8.5 8.5 0 1 1 21 11.5z"/>',
    link: '<path d="M10 13a5 5 0 0 0 7.5.5l3-3a5 5 0 0 0-7-7l-1.7 1.7"/><path d="M14 11a5 5 0 0 0-7.5-.5l-3 3a5 5 0 0 0 7 7l1.7-1.7"/>',
    x: '<path d="M18 6L6 18"/><path d="M6 6l12 12"/>',
    plus: '<path d="M12 5v14"/><path d="M5 12h14"/>',
    info: '<circle cx="12" cy="12" r="9"/><path d="M12 11v5"/><path d="M12 8h.01"/>',
    help: '<circle cx="12" cy="12" r="9"/><path d="M9.2 9a3 3 0 0 1 5.7 1.2c0 2-2.9 2.3-2.9 4"/><path d="M12 17.5h.01"/>',
    monitor: '<rect x="2.5" y="4" width="19" height="13" rx="2.5"/><path d="M8 21h8"/><path d="M12 17v4"/>',
    radio: '<circle cx="12" cy="12" r="2.5"/><path d="M7.8 7.8a6 6 0 0 0 0 8.4"/><path d="M16.2 7.8a6 6 0 0 1 0 8.4"/><path d="M4.9 4.9a10 10 0 0 0 0 14.2"/><path d="M19.1 4.9a10 10 0 0 1 0 14.2"/>',
    send: '<path d="M22 2L11 13"/><path d="M22 2l-7 20-4-9-9-4z"/>',
    save: '<path d="M19 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h11l5 5v11a2 2 0 0 1-2 2z"/><path d="M7 3v6h8V3"/><path d="M7 21v-7h10v7"/>',
    pin: '<path d="M20 10c0 6-8 12-8 12s-8-6-8-12a8 8 0 0 1 16 0z"/><circle cx="12" cy="10" r="3"/>',
    home: '<path d="M3 11l9-8 9 8"/><path d="M5 10v10h14V10"/><path d="M10 20v-6h4v6"/>',
    list: '<path d="M8 6h13"/><path d="M8 12h13"/><path d="M8 18h13"/><path d="M3.5 6h.01"/><path d="M3.5 12h.01"/><path d="M3.5 18h.01"/>',
    folder: '<path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/>',
    edit: '<path d="M12 20h9"/><path d="M16.5 3.5a2.1 2.1 0 0 1 3 3L7 19l-4 1 1-4z"/>',
    sliders: '<path d="M4 21v-7"/><path d="M4 10V3"/><path d="M12 21v-9"/><path d="M12 8V3"/><path d="M20 21v-5"/><path d="M20 12V3"/><path d="M1.5 14h5"/><path d="M9.5 8h5"/><path d="M17.5 16h5"/>',
    eye: '<path d="M2 12s3.6-7 10-7 10 7 10 7-3.6 7-10 7-10-7-10-7z"/><circle cx="12" cy="12" r="3"/>',
    siren: '<path d="M7 18v-6a5 5 0 0 1 10 0v6"/><path d="M5 21h14"/><path d="M12 3v2"/><path d="M4.2 6.2l1.4 1.4"/><path d="M19.8 6.2l-1.4 1.4"/>',
    handHeart: '<path d="M11 14l-2.5-2.5a2 2 0 0 1 2.8-2.8l1.2 1.2 1.2-1.2a2 2 0 0 1 2.8 2.8L13 14"/><path d="M3 13l4 4 3 1h5l5-4"/><path d="M3 20h18"/>',
    barChart: '<path d="M4 20V10"/><path d="M10 20V4"/><path d="M16 20v-7"/><path d="M22 20H2"/>',
    trend: '<path d="M3 17l6-6 4 4 8-8"/><path d="M15 7h6v6"/>',
    footsteps: '<path d="M6 3c1.4 0 2.3 1.2 2.3 2.8 0 1.5-.7 2.8-1.4 4-.5.8-1 1.6-2 1.6-1.2 0-2-1-2-2.4C2.9 7 3.7 5.2 4.5 4.1 4.9 3.5 5.4 3 6 3z"/><path d="M5.6 13.6c.9-.2 1.8.2 2.2 1 .4.9.1 1.8-.6 2.4-.6.5-1.4.6-2.1.2-.8-.5-1.1-1.4-.8-2.2.2-.7.7-1.2 1.3-1.4z"/><path d="M17 8c1.4 0 2.3 1.2 2.3 2.8 0 1.5-.7 2.8-1.4 4-.5.8-1 1.6-2 1.6-1.2 0-2-1-2-2.4 0-2 0-3.8.8-4.9.4-.6.9-1.1 1.5-1.1z"/><path d="M16.6 18.6c.9-.2 1.8.2 2.2 1 .4.9.1 1.8-.6 2.4-.6.5-1.4.6-2.1.2-.8-.5-1.1-1.4-.8-2.2.2-.7.7-1.2 1.3-1.4z"/>',
    spark: '<path d="M12 3l1.8 5.2L19 10l-5.2 1.8L12 17l-1.8-5.2L5 10l5.2-1.8z"/>',
    filter: '<path d="M3 5h18l-7 8v6l-4 2v-8z"/>',
  };

  HY.icon = function (name, size, cls) {
    const def = ICONS[name] || ICONS.info;
    const s = size || 20;
    if (typeof def === "object" && def.fill) {
      return `<svg class="ico ${cls || ""}" width="${s}" height="${s}" viewBox="0 0 24 24" fill="currentColor" stroke="none" aria-hidden="true">${def.fill}</svg>`;
    }
    return `<svg class="ico ${cls || ""}" width="${s}" height="${s}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${def}</svg>`;
  };

  /* ------------------------------------------------------------------ API */
  HY.api = async function (path, options) {
    const opts = Object.assign({ method: "GET" }, options || {});
    const fetchOpts = { method: opts.method, credentials: "same-origin", headers: Object.assign({}, opts.headers || {}) };
    if (opts.body !== undefined) {
      fetchOpts.headers["Content-Type"] = "application/json";
      fetchOpts.body = JSON.stringify(opts.body);
    }
    let response;
    try {
      response = await fetch(path, fetchOpts);
    } catch (networkError) {
      const err = new Error("서버에 연결할 수 없습니다. 잠시 후 다시 시도해 주세요.");
      err.code = "network";
      err.status = 0;
      throw err;
    }
    let data = null;
    const text = await response.text();
    if (text) {
      try {
        data = JSON.parse(text);
      } catch (parseError) {
        data = null;
      }
    }
    if (!response.ok) {
      const info = (data && data.error) || {};
      const err = new Error(info.message || `요청을 처리하지 못했습니다. (${response.status})`);
      err.code = info.code || "http_error";
      err.status = response.status;
      err.details = info.details || null;
      if (response.status === 401 && !opts.skipAuthRedirect && typeof HY.onUnauthorized === "function") {
        HY.onUnauthorized();
      }
      throw err;
    }
    return data;
  };

  /* --------------------------------------------------------------- toasts */
  HY.toast = function (message, type) {
    const wrap = document.getElementById("toast-wrap");
    if (!wrap) return;
    const el = document.createElement("div");
    el.className = `toast toast-${type || "info"}`;
    const iconName = type === "success" ? "checkCircle" : type === "error" ? "alert" : type === "warn" ? "alert" : "info";
    el.innerHTML = `<span class="toast-ico">${HY.icon(iconName, 18)}</span><span class="toast-msg">${esc(message)}</span>`;
    wrap.appendChild(el);
    requestAnimationFrame(() => el.classList.add("show"));
    window.setTimeout(() => {
      el.classList.remove("show");
      window.setTimeout(() => el.remove(), 260);
    }, type === "error" ? 5200 : 3400);
  };

  /* --------------------------------------------------------------- modals */
  HY.confirm = function (opts) {
    const o = Object.assign({ title: "확인", body: "", confirmLabel: "확인", cancelLabel: "취소", tone: "primary" }, opts || {});
    return new Promise((resolve) => {
      const root = document.getElementById("modal-root");
      root.innerHTML = `
        <div class="modal-backdrop" data-modal-close>
          <div class="modal-card" role="dialog" aria-modal="true" aria-label="${HY.attr(o.title)}">
            <h3 class="modal-title">${esc(o.title)}</h3>
            <div class="modal-body">${o.body}</div>
            <div class="modal-actions">
              <button type="button" class="btn btn-ghost" data-modal-cancel>${esc(o.cancelLabel)}</button>
              <button type="button" class="btn btn-${o.tone === "danger" ? "danger" : "primary"}" data-modal-ok>${esc(o.confirmLabel)}</button>
            </div>
          </div>
        </div>`;
      const close = (result) => {
        root.innerHTML = "";
        document.removeEventListener("keydown", onKey);
        resolve(result);
      };
      const onKey = (ev) => {
        if (ev.key === "Escape") close(false);
      };
      document.addEventListener("keydown", onKey);
      root.querySelector("[data-modal-ok]").addEventListener("click", () => close(true));
      root.querySelector("[data-modal-cancel]").addEventListener("click", () => close(false));
      root.querySelector("[data-modal-close]").addEventListener("click", (ev) => {
        if (ev.target === ev.currentTarget) close(false);
      });
      root.querySelector("[data-modal-ok]").focus();
    });
  };

  /* ---------------------------------------------------------------- labels */
  HY.SOURCE_LABELS = {
    virtual_demo_30d: "가상 일별 데이터",
    sensor_simulator: "센서 시뮬레이터",
    arduino_realtime: "실제 슬리퍼",
    simul_public_replay: "SIMUL 공개 데이터 재생",
    virtual_demo: "가상 일별 데이터",
  };

  HY.sourceLabel = function (source, fallback) {
    if (fallback) return fallback;
    return HY.SOURCE_LABELS[source] || source || "출처 미상";
  };

  HY.sourceBadge = function (source, label) {
    const s = source || "unknown";
    const text = label || HY.sourceLabel(s);
    return `<span class="badge badge-source source-${esc(s)}">${esc(text)}</span>`;
  };

  HY.connectionMeta = function (status) {
    const map = {
      connected: { cls: "ok", label: "연결됨", icon: "wifi" },
      stale: { cls: "warn", label: "신호 지연", icon: "wifi" },
      offline: { cls: "bad", label: "연결 끊김", icon: "wifiOff" },
      no_data: { cls: "muted", label: "수신 대기", icon: "wifiOff" },
    };
    return map[status] || { cls: "muted", label: "연결 정보 없음", icon: "wifiOff" };
  };

  HY.displayTone = function (state) {
    if (state === "walking") return "ok";
    if (state === "standing") return "info";
    if (state === "checking" || state === "preparing") return "muted";
    if (state === "disconnected" || state === "measurement_stopped" || state === "not_worn") return "bad";
    if (state === "wear_unconfirmed" || state === "calibration_required" || state === "insufficient" || state === "hold") return "warn";
    return "muted";
  };

  HY.resultTone = function (status) {
    if (!status) return "muted";
    if (status.includes("안부 확인 필요") || status.includes("급격") || status.includes("점진")) return "bad";
    if (status.includes("하락 관찰") || status.includes("기기 확인")) return "warn";
    if (status.includes("평소 범위")) return "ok";
    if (status.includes("형성 중")) return "info";
    return "muted";
  };

  HY.activityTone = function (status) {
    if (!status) return "muted";
    if (status === "안부 확인") return "bad";
    if (status === "하락 관찰") return "warn";
    if (status === "평소 범위") return "ok";
    if (status === "형성 중") return "info";
    return "muted";
  };

  HY.caseTone = function (status) {
    const map = {
      guardian_pending: "warn",
      guardian_responded: "bad",
      social_worker_confirmed: "info",
      consult_saved: "info",
      recontact_planned: "ok",
      participation_withdrawn: "muted",
    };
    return map[status] || "muted";
  };

  HY.CASE_STATUS_LABELS = {
    guardian_pending: "보호자 응답 대기",
    guardian_responded: "보호자 응답 도착",
    social_worker_confirmed: "복지사 확인 단계",
    consult_saved: "상담 저장 완료",
    recontact_planned: "재연락 예정",
    participation_withdrawn: "참여 철회",
  };

  HY.CASE_STEPS = [
    { key: "opened", label: "접수" },
    { key: "guardian", label: "보호자 응답" },
    { key: "sw", label: "복지사 확인" },
    { key: "consult", label: "상담 저장" },
    { key: "recontact", label: "재연락" },
  ];

  HY.GUARDIAN_RESPONSE_LABELS = {
    request_review: "걱정돼요 · 복지사 확인 요청",
    ok: "괜찮아요",
    decline_sharing: "공유 중단",
  };

  HY.GUARDIAN_RESPONSE_SHORT = {
    request_review: "걱정돼요",
    ok: "괜찮아요",
    decline_sharing: "공유 중단",
  };

  HY.ELDER_RESPONSE_LABELS = {
    ok: "괜찮아요",
    need_help: "도움이 필요해요",
    help_request: "긴급 도움 요청",
  };

  /* 어르신 상태 선택 6가지: 괜찮아요는 ok, 나머지는 실제 need_help 응답에 선택 문구를 메시지로 저장한다. */
  HY.ELDER_STATUS_OPTIONS = [
    { key: "ok", label: "괜찮아요", icon: "smile", response_type: "ok", message: "", tone: "ok" },
    { key: "sick", label: "몸이 아파요", icon: "pill", response_type: "need_help", message: "몸이 아파요", tone: "warn" },
    { key: "meal", label: "밥을 못 먹었어요", icon: "meal", response_type: "need_help", message: "밥을 못 먹었어요", tone: "warn" },
    { key: "sleep", label: "잠을 못 잤어요", icon: "moon", response_type: "need_help", message: "잠을 못 잤어요", tone: "warn" },
    { key: "lonely", label: "적적해요", icon: "lonely", response_type: "need_help", message: "적적해요", tone: "warn" },
    { key: "hospital", label: "병원에 가야 해요", icon: "hospital", response_type: "need_help", message: "병원에 가야 해요", tone: "warn" },
  ];

  HY.FALL_STATUS_LABELS = {
    normal: "정상 상태",
    fall_suspected: "낙상 의심 상황 발생",
    awaiting_elder_check: "본인 안부 확인 대기",
    elder_ok: "본인 괜찮음 응답",
    elder_help_requested: "본인 도움 요청",
    awaiting_guardian_check: "보호자 확인 대기",
    handed_to_social_worker: "담당 복지사 인계",
    social_worker_acknowledged: "담당자 접수",
    completed: "처리 완료",
  };

  HY.FALL_HANDOFF_LABELS = {
    elder_help_request: "본인이 도움을 요청함",
    elder_timeout_no_guardian: "본인 응답 시간 초과 · 등록된 보호자 없음",
    guardian_timeout: "보호자 응답 시간 초과",
    guardian_unavailable: "보호자 확인 불가",
    guardian_request_review: "보호자가 복지사 확인 요청",
    manual_social_worker_handoff: "복지사가 직접 인계",
    sharing_declined: "보호자 공유 중단",
  };

  HY.FALL_RESOLUTION_LABELS = {
    elder_reported_ok: "본인이 괜찮다고 응답함",
    guardian_reported_ok: "보호자가 괜찮다고 확인함",
    completed_by_social_worker: "복지사가 처리 완료함",
    demo_reset: "시연 종료",
    participation_withdrawn: "참여 철회로 종료",
  };

  HY.FALL_EVENT_LABELS = {
    simulated_fall_triggered: "가상 낙상 의심 상황 발생",
    elder_check_waiting: "본인 안부 확인 요청",
    elder_response_ok: "본인 괜찮음 응답",
    elder_response_help_requested: "본인 도움 요청",
    guardian_check_requested: "보호자 확인 요청",
    guardian_response_ok: "보호자 괜찮음 확인",
    handoff_to_social_worker: "담당 복지사 인계",
    social_worker_acknowledged: "담당자 접수",
    social_worker_completed: "처리 완료",
    demo_reset: "시연 종료",
    participation_withdrawn: "참여 철회",
  };

  HY.fallEventLabel = function (eventType) {
    return HY.FALL_EVENT_LABELS[eventType] || eventType || "상태 변경";
  };

  HY.ruleLabels = {
    rapid_drop: "급격한 감소",
    cumulative_decline: "점진적 감소",
  };

  HY.ruleLabel = function (rule) {
    return HY.ruleLabels[rule] || rule;
  };

  HY.BASELINE_STATUS_LABELS = {
    ready: "기준선 준비됨",
    forming: "기준선 형성 중",
    unconfirmed: "미측정",
    no_current: "현재 값 없음",
    zero_spread: "판정 보류",
  };

  HY.STABILITY_STATUS_LABELS = {
    unconfirmed: "미측정",
    forming: "기준선 형성 중",
    hold_zero_spread: "판정 보류",
    value_only_threshold_unconfirmed: "값만 제공 · 기준 미확정",
    change_watch_demo: "평소 범위 벗어남 (시연 기준)",
    within_usual_range_demo: "평소 범위 (시연 기준)",
  };

  HY.USAGE_LABELS = {
    unknown: "이용 여부 미확인",
    currently_using: "기존 이용 중",
    not_using: "이용하지 않음",
  };

  /* ------------------------------------------------------ human-friendly text */
  HY.plainStatus = function (today) {
    if (!today) return "확인 중이에요";
    if (today.collection_state === "missing") return "기록이 없어요";
    if (today.collection_state === "insufficient") return "측정이 부족해요";
    if (today.device_check) return "슬리퍼를 확인해 주세요";
    if (today.activity_signal) return "평소보다 활동이 줄었어요";
    if (today.activity_status === "평소 범위") return "평소와 비슷해요";
    if (today.activity_status === "형성 중") return "평소 활동을 알아가는 중이에요";
    return "확인 중이에요";
  };

  HY.humanReason = function (today, caseInfo, guardianResponse) {
    if (!today) return "";
    const parts = [];
    if (today.collection_state === "missing" || today.collection_state === "insufficient") {
      const streak = today.missing_streak || 0;
      if (streak >= 2) parts.push(`${streak}일 동안 슬리퍼 기록이 없어요.`);
      else if (today.collection_state === "missing") parts.push("오늘 슬리퍼 기록이 없어요.");
      else parts.push("오늘 측정이 충분하지 않아요.");
    } else if (today.device_check) {
      parts.push(`${today.missing_streak || 2}일 동안 슬리퍼 기록이 없어요.`);
    }
    if (today.activity_signal) {
      const rate = today.decrease_rate_pct;
      if (rate !== null && rate !== undefined && Number(rate) > 0) {
        const r = Number(rate);
        parts.push(`평소보다 걸음 수가 ${r.toFixed(Math.abs(r % 1) < 0.05 ? 0 : 1)}% 감소했어요.`);
      }
      const rules = today.signal_rules || [];
      const streak = Math.max(today.z_streak || 0, today.d_streak || 0);
      if (rules.includes("rapid_drop") && rules.includes("cumulative_decline")) {
        parts.push(streak >= 2 ? `${streak}일 연속 활동량이 크게 줄었어요.` : "활동량이 갑자기 줄고 있어요.");
      } else if (rules.includes("rapid_drop")) {
        parts.push("갑자기 활동량이 크게 줄었어요.");
      } else if (rules.includes("cumulative_decline")) {
        parts.push("최근 며칠간 활동량이 조금씩 줄고 있어요.");
      }
    }
    if (guardianResponse) {
      if (guardianResponse.response_type === "request_review") parts.push("보호자님이 걱정된다고 답하셨어요.");
      else if (guardianResponse.response_type === "ok") parts.push("보호자님은 괜찮다고 답하셨어요.");
      else if (guardianResponse.response_type === "decline_sharing") parts.push("보호자가 공유를 중단했어요.");
    }
    if (caseInfo) {
      if (caseInfo.status === "guardian_pending" && !guardianResponse) parts.push("보호자님의 답변을 기다리고 있어요.");
      else if (caseInfo.status === "social_worker_confirmed") parts.push("상담을 저장해 주세요.");
      else if (caseInfo.status === "consult_saved") parts.push("재연락 일정을 정해 주세요.");
      else if (caseInfo.status === "recontact_planned") parts.push("재연락 예정일이 등록되었어요.");
    }
    if (!parts.length) {
      if (today.activity_status === "평소 범위") parts.push("평소 활동 범위를 유지하고 있어요.");
      else if (today.activity_status === "형성 중") parts.push("평소 활동량을 알아가는 중이에요.");
      else parts.push("특이 사항이 없어요.");
    }
    return parts.join(" ");
  };

  HY.priorityOf = function (entry, rtEntry) {
    const today = Object.assign({}, (entry && entry.today) || {}, (rtEntry && rtEntry.daily && rtEntry.daily.today) || {});
    const caseInfo = (rtEntry && rtEntry.daily && rtEntry.daily.case !== undefined ? rtEntry.daily.case : entry.case) || null;
    const fall = rtEntry ? rtEntry.fall_event : null;
    if (fall && fall.is_active && fall.status !== "completed" && fall.status !== "elder_ok") {
      return { rank: 0, label: "즉시 확인", tone: "bad", why: "가상 낙상 의심 시연이 진행 중이에요." };
    }
    if (caseInfo && caseInfo.is_open) {
      if (caseInfo.status === "guardian_responded") return { rank: 1, label: "확인 필요", tone: "bad", why: "보호자님이 걱정된다고 답하셨어요. 확인이 필요해요." };
      if (caseInfo.status === "social_worker_confirmed") return { rank: 1, label: "확인 필요", tone: "warn", why: "상담을 저장해 주세요." };
      if (caseInfo.status === "consult_saved") return { rank: 2, label: "관찰", tone: "info", why: "상담이 저장되었어요. 재연락 일정을 정해 주세요." };
      if (caseInfo.status === "recontact_planned") return { rank: 3, label: "관찰", tone: "ok", why: "재연락 예정일이 등록되었어요." };
      if (caseInfo.status === "guardian_pending") {
        if (today.activity_signal) return { rank: 1, label: "확인 필요", tone: "warn", why: HY.humanReason(today, caseInfo, null) };
        return { rank: 2, label: "확인 필요", tone: "warn", why: HY.humanReason(today, caseInfo, null) };
      }
    }
    if (today.activity_signal) return { rank: 1, label: "확인 필요", tone: "warn", why: HY.humanReason(today, caseInfo, null) };
    if (today.device_check || today.collection_state === "missing") return { rank: 2, label: "기기 확인", tone: "warn", why: HY.humanReason(today, caseInfo, null) };
    return { rank: 3, label: "평소 범위", tone: "ok", why: HY.humanReason(today, caseInfo, null) };
  };

  /* 케이스 단계: 실제 처리 이력에 따라 완료/진행/생략/대기를 구분한다. */
  HY.caseStepStates = function (caseInfo, transitions, myResponses) {
    const status = caseInfo ? caseInfo.status : null;
    const steps = HY.CASE_STEPS.map((s) => ({ key: s.key, label: s.label, state: "pending" }));
    if (!caseInfo) return steps;
    const set = (key, state) => {
      const s = steps.find((x) => x.key === key);
      if (s) s.state = state;
    };
    set("opened", "done");
    if (status === "participation_withdrawn") return steps;
    const trans = transitions || [];
    const handoffTrans = trans.find((t) => typeof t.event === "string" && t.event.indexOf("handoff:") === 0);
    const hasGuardianResponse = trans.some((t) => t.event === "guardian_response") || (myResponses && myResponses.length > 0);
    const guardianSkipped = !hasGuardianResponse && status !== "guardian_pending" && (!!handoffTrans || status === "social_worker_confirmed");
    if (status === "guardian_pending") {
      set("guardian", "current");
    } else if (guardianSkipped) {
      set("guardian", "skipped");
    } else {
      set("guardian", "done");
    }
    if (status === "guardian_responded" || status === "social_worker_confirmed") set("sw", "current");
    else if (status === "consult_saved" || status === "recontact_planned") set("sw", "done");
    if (status === "consult_saved") {
      set("consult", "done");
      set("recontact", "current");
    } else if (status === "recontact_planned") {
      set("consult", "done");
      set("recontact", "done");
    }
    return steps;
  };

  /* 낙상 시연 단계: 실제 이력에 따라 완료/진행/생략/대기를 구분한다. */
  HY.fallStepStates = function (event) {
    const defs = [
      { key: "occurred", label: "상황 발생" },
      { key: "elder", label: "본인 확인" },
      { key: "guardian", label: "보호자 확인" },
      { key: "handoff", label: "복지사 인계" },
      { key: "ack", label: "접수" },
      { key: "done", label: "처리 완료" },
    ];
    const steps = defs.map((d) => ({ key: d.key, label: d.label, state: "pending" }));
    if (!event) return steps;
    const set = (key, state) => {
      const s = steps.find((x) => x.key === key);
      if (s) s.state = state;
    };
    const status = event.status;
    const reason = event.handoff_reason;
    const resolution = event.resolution;
    const hist = (event.history || []).map((h) => h.event_type);
    const has = (t) => hist.indexOf(t) >= 0;
    set("occurred", "done");
    // 본인 확인
    if (event.elder_response) set("elder", "done");
    else if (status === "awaiting_elder_check") set("elder", "current");
    else if (status === "awaiting_guardian_check" || has("guardian_check_requested") || (event.handed_off_at && !event.elder_response)) set("elder", "skipped");
    // 보호자 확인
    if (event.guardian_response) set("guardian", "done");
    else if (status === "awaiting_guardian_check") set("guardian", "current");
    else if (status === "elder_ok" || reason === "elder_help_request" || reason === "elder_timeout_no_guardian" || reason === "guardian_timeout" || reason === "guardian_unavailable") set("guardian", "skipped");
    else if (status === "completed" && resolution === "elder_reported_ok") set("guardian", "skipped");
    // 복지사 인계
    if (event.handed_off_at || status === "social_worker_acknowledged" || (status === "completed" && resolution === "completed_by_social_worker")) set("handoff", "done");
    else if (status === "elder_ok" || (status === "completed" && resolution === "guardian_reported_ok")) set("handoff", "skipped");
    // 접수
    if (event.acknowledged_at) set("ack", "done");
    else if (status === "handed_to_social_worker") set("ack", "current");
    else if (status === "elder_ok" || (status === "completed" && (resolution === "guardian_reported_ok" || resolution === "elder_reported_ok" || resolution === "completed_by_social_worker"))) set("ack", "skipped");
    // 처리 완료
    if (status === "completed") set("done", "done");
    else if (status === "social_worker_acknowledged" || status === "elder_ok") set("done", "current");
    return steps;
  };

  HY.stepsHTML = function (steps, cls) {
    return `<ol class="steps ${cls || ""}">${steps
      .map((s) => {
        const mark = s.state === "done" ? HY.icon("check", 12) : s.state === "skipped" ? "–" : "";
        return `<li class="step step-${s.state}"><span class="step-dot">${mark}</span><span class="step-label">${esc(s.label)}${s.state === "skipped" ? '<em>생략</em>' : ""}</span></li>`;
      })
      .join("")}</ol>`;
  };

  /* ------------------------------------------------------------ busy helper */
  HY.withBusy = async function (btn, fn) {
    if (btn && btn.dataset && btn.dataset.busy === "1") return undefined;
    const prevDisabled = btn ? btn.disabled : false;
    const prevHtml = btn ? btn.innerHTML : "";
    if (btn) {
      btn.dataset.busy = "1";
      btn.disabled = true;
      btn.classList.add("is-busy");
      if (!btn.dataset.keepLabel) btn.innerHTML = `<span class="spinner" aria-hidden="true"></span>${esc(btn.dataset.busyLabel || "처리 중…")}`;
    }
    try {
      return await fn();
    } finally {
      if (btn) {
        btn.dataset.busy = "0";
        btn.disabled = prevDisabled;
        btn.classList.remove("is-busy");
        btn.innerHTML = prevHtml;
      }
    }
  };

  /* --------------------------------------------------------------- helpers */
  HY.qs = function (selector, root) {
    return (root || document).querySelector(selector);
  };
  HY.qsa = function (selector, root) {
    return Array.from((root || document).querySelectorAll(selector));
  };

  HY.pill = function (text, tone, iconName) {
    return `<span class="pill pill-${tone || "muted"}">${iconName ? HY.icon(iconName, 13) : ""}${esc(text)}</span>`;
  };

  HY.emptyState = function (iconName, title, body) {
    return `<div class="empty-state"><div class="empty-ico">${HY.icon(iconName || "info", 24)}</div><div><p class="empty-title">${esc(title)}</p>${body ? `<p class="empty-body">${body}</p>` : ""}</div></div>`;
  };

  HY.demoBadge = function (text) {
    return `<span class="badge badge-demo">${esc(text || "가상 시연")}</span>`;
  };

  HY.dash = function (value, suffix) {
    if (value === null || value === undefined || value === "") return '<span class="unmeasured">미측정</span>';
    return `${esc(value)}${suffix || ""}`;
  };
})();
