/* 효자신 v3 연동 웹 — 공통 코어 (v3 API 클라이언트·토큰·포맷·아이콘·라벨) */
(function () {
  "use strict";
  const HY = (window.HY = window.HY || {});
  HY.views = HY.views || {};
  HY.cfg = window.HY_V3_CONFIG || {};

  const SESSION_TAB = "hyojasin_v3_session_tab";
  const SESSION_PERSIST = "hyojasin_v3_session_persistent";
  const ACTIVE_ROLE = "hyojasin_v3_active_role";

  HY.state = {
    account: null, // {user_id, role, display_name, elders:[{id, alias}], token}
    route: { name: "login", params: {} },
    view: null,
    backendHealth: null,
    booted: false,
  };

  /* ------------------------------------------------------------ escaping */
  const ESC_MAP = { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" };
  HY.esc = function (value) {
    if (value === null || value === undefined) return "";
    return String(value).replace(/[&<>"']/g, (ch) => ESC_MAP[ch]);
  };
  const esc = HY.esc;
  HY.attr = (value) => esc(value).replace(/\n/g, " ");

  /* ----------------------------------------------------------- formatting */
  HY.fmtInt = function (value) {
    if (value === null || value === undefined || value === "" || Number.isNaN(Number(value))) return "—";
    return Math.round(Number(value)).toLocaleString("ko-KR");
  };
  HY.fmtNum = function (value, digits) {
    if (value === null || value === undefined || value === "" || Number.isNaN(Number(value))) return "—";
    const d = digits === undefined ? 1 : digits;
    return Number(value).toLocaleString("ko-KR", { maximumFractionDigits: d, minimumFractionDigits: 0 });
  };
  function toDate(value) {
    if (!value) return null;
    if (value instanceof Date) return value;
    const d = new Date(value);
    return Number.isNaN(d.getTime()) ? null : d;
  }
  HY.toDate = toDate;
  HY.fmtHM = function (value) {
    const d = toDate(value);
    return d ? d.toLocaleTimeString("ko-KR", { hour: "2-digit", minute: "2-digit", hour12: false }) : "—";
  };
  HY.fmtTime = function (value) {
    const d = toDate(value);
    return d ? d.toLocaleTimeString("ko-KR", { hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: false }) : "—";
  };
  HY.fmtDate = function (value) {
    if (!value) return "—";
    if (typeof value === "string" && /^\d{4}-\d{2}-\d{2}$/.test(value)) {
      const p = value.split("-");
      return `${Number(p[1])}월 ${Number(p[2])}일`;
    }
    const d = toDate(value);
    return d ? d.toLocaleDateString("ko-KR", { month: "long", day: "numeric" }) : String(value);
  };
  HY.fmtDateFull = function (value) {
    if (!value) return "—";
    if (typeof value === "string" && /^\d{4}-\d{2}-\d{2}$/.test(value)) {
      const p = value.split("-");
      return `${p[0]}년 ${Number(p[1])}월 ${Number(p[2])}일`;
    }
    const d = toDate(value);
    return d ? d.toLocaleDateString("ko-KR", { year: "numeric", month: "long", day: "numeric" }) : String(value);
  };
  HY.fmtDateTime = function (value) {
    const d = toDate(value);
    return d ? d.toLocaleString("ko-KR", { month: "long", day: "numeric", hour: "2-digit", minute: "2-digit", hour12: false }) : "—";
  };
  HY.fmtShortDateTime = function (value) {
    const d = toDate(value);
    return d ? d.toLocaleString("ko-KR", { month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit", hour12: false }) : "—";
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

  /* ---------------------------------------------------------------- icons */
  const ICONS = {
    logo: { fill: '<ellipse cx="8.1" cy="8.9" rx="2.55" ry="4.15" transform="rotate(-9 8.1 8.9)"/><ellipse cx="8.9" cy="16.3" rx="1.85" ry="2.05"/><ellipse cx="15.9" cy="8.9" rx="2.55" ry="4.15" transform="rotate(9 15.9 8.9)"/><ellipse cx="15.1" cy="16.3" rx="1.85" ry="2.05"/>' },
    smile: '<circle cx="12" cy="12" r="9"/><path d="M8.2 14.2c.9 1.5 2.2 2.3 3.8 2.3s2.9-.8 3.8-2.3"/><path d="M9 9.6h.01"/><path d="M15 9.6h.01"/>',
    pill: '<path d="M10.5 3.5l10 10a3.54 3.54 0 0 1-5 5l-10-10a3.54 3.54 0 0 1 5-5z"/><path d="M8 8l8 8"/>',
    meal: '<path d="M3.5 12.5h17a8.5 8.5 0 0 1-17 0z"/><path d="M8.5 8.5c0-1.4 1.2-1.7 1.2-3.2"/><path d="M12 8.5c0-1.4 1.2-1.7 1.2-3.2"/><path d="M15.5 8.5c0-1.4 1.2-1.7 1.2-3.2"/><path d="M8 21h8"/>',
    moon: '<path d="M20.5 13.2A8.6 8.6 0 1 1 10.8 3.5a6.8 6.8 0 0 0 9.7 9.7z"/>',
    lonely: '<path d="M20.8 5.6a5 5 0 0 0-7.1 0L12 7.3l-1.7-1.7a5 5 0 1 0-7.1 7.1L12 21l8.8-8.3a5 5 0 0 0 0-7.1z"/>',
    hospital: '<path d="M4 21V8.5L12 4l8 4.5V21"/><path d="M2.5 21h19"/><path d="M9.5 21v-5h5v5"/><path d="M12 9v4"/><path d="M10 11h4"/>',
    activity: '<path d="M3 12h4l2.5-7 4 14 2.5-7H21"/>',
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
    map: '<path d="M9 4L3 6v14l6-2 6 2 6-2V4l-6 2-6-2z"/><path d="M9 4v14"/><path d="M15 6v14"/>',
    clipboard: '<rect x="5" y="4" width="14" height="17" rx="2.5"/><path d="M9 4.5h6v3H9z"/><path d="M9 11h6"/><path d="M9 15h4"/>',
    building: '<path d="M4 21V5a2 2 0 0 1 2-2h7a2 2 0 0 1 2 2v16"/><path d="M15 9h3a2 2 0 0 1 2 2v10"/><path d="M2.5 21h19"/><path d="M8 7h3"/><path d="M8 11h3"/><path d="M8 15h3"/>',
    lock: '<rect x="4" y="10" width="16" height="11" rx="2.5"/><path d="M8 10V7a4 4 0 0 1 8 0v3"/>',
  };
  HY.icon = function (name, size, cls) {
    const def = ICONS[name] || ICONS.info;
    const s = size || 20;
    if (typeof def === "object" && def.fill) {
      return `<svg class="ico ${cls || ""}" width="${s}" height="${s}" viewBox="0 0 24 24" fill="currentColor" stroke="none" aria-hidden="true">${def.fill}</svg>`;
    }
    return `<svg class="ico ${cls || ""}" width="${s}" height="${s}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${def}</svg>`;
  };

  /* -------------------------------------------------------------- session */
  HY.session = {
    get() {
      try {
        const active = sessionStorage.getItem(ACTIVE_ROLE);
        if (active === "worker" || active === "admin") {
          return JSON.parse(sessionStorage.getItem(SESSION_TAB) || "null");
        }
        if (active === "guardian" || active === "elder") {
          return JSON.parse(localStorage.getItem(SESSION_PERSIST) || "null");
        }
        // 새 탭: 보호자·어르신 지속 세션만 이어받는다(복지사·관리자는 탭 종료 시 로그아웃).
        return JSON.parse(localStorage.getItem(SESSION_PERSIST) || "null");
      } catch (e) {
        return null;
      }
    },
    set(session) {
      HY.session.clear();
      if (!session) return;
      const persistent = session.role === "guardian" || session.role === "elder";
      (persistent ? localStorage : sessionStorage).setItem(persistent ? SESSION_PERSIST : SESSION_TAB, JSON.stringify(session));
      sessionStorage.setItem(ACTIVE_ROLE, session.role);
    },
    clear() {
      const active = sessionStorage.getItem(ACTIVE_ROLE);
      sessionStorage.removeItem(SESSION_TAB);
      sessionStorage.removeItem(ACTIVE_ROLE);
      if (active === "guardian" || active === "elder") localStorage.removeItem(SESSION_PERSIST);
    },
  };

  /* ------------------------------------------------------------------ API */
  HY.api = async function (path, options) {
    const opts = Object.assign({ method: "GET" }, options || {});
    const fetchOpts = { method: opts.method, headers: Object.assign({}, opts.headers || {}) };
    const session = HY.session.get();
    if (session && session.token && !opts.noAuth) fetchOpts.headers["Authorization"] = `Bearer ${session.token}`;
    if (opts.body !== undefined) {
      fetchOpts.headers["Content-Type"] = "application/json";
      fetchOpts.body = JSON.stringify(opts.body);
    }
    let response;
    try {
      response = await fetch((HY.cfg.apiBase || "/api/v1") + path, fetchOpts);
    } catch (e) {
      const err = new Error("신규 백엔드에 연결할 수 없습니다. 서버가 실행 중인지 확인해 주세요.");
      err.code = "NETWORK";
      err.status = 0;
      throw err;
    }
    const text = await response.text();
    let data = null;
    if (text) {
      try {
        data = JSON.parse(text);
      } catch (e) {
        data = null;
      }
    }
    if (!response.ok) {
      const info = (data && data.error) || {};
      const err = new Error(info.message || `요청을 처리하지 못했습니다. (${response.status})`);
      err.code = info.code || "HTTP_ERROR";
      err.status = response.status;
      err.detail = info.detail || null;
      if (response.status === 401 && !opts.skipAuthRedirect && typeof HY.onUnauthorized === "function") HY.onUnauthorized();
      throw err;
    }
    return data;
  };

  HY.login = async function (username, password) {
    const res = await HY.api("/auth/login", { method: "POST", body: { username, password }, noAuth: true, skipAuthRedirect: true });
    HY.session.set({ token: res.token, role: res.role, user_id: res.user_id, elder_id: res.elder_id, username });
    return HY.loadMe();
  };

  HY.loadMe = async function () {
    const session = HY.session.get();
    if (!session) return null;
    const me = await HY.api("/me", { skipAuthRedirect: true });
    const elderId = me.elder_id !== undefined && me.elder_id !== null ? me.elder_id : session.elder_id !== undefined ? session.elder_id : null;
    const account = Object.assign({}, me, { token: session.token, username: session.username || me.username || "", elder_id: elderId });
    HY.state.account = account;
    return account;
  };

  HY.logout = function () {
    HY.session.clear();
    HY.state.account = null;
    if (location.hash !== "#/login") location.hash = "#/login";
    else if (typeof HY.navigate === "function") HY.navigate();
  };

  HY.onUnauthorized = function () {
    HY.session.clear();
    HY.state.account = null;
    HY.toast("로그인이 만료되었어요. 다시 로그인해 주세요.", "warn");
    if (location.hash !== "#/login") location.hash = "#/login";
    else if (typeof HY.navigate === "function") HY.navigate();
  };

  HY.health = async function () {
    try {
      const res = await HY.api("/health", { noAuth: true, skipAuthRedirect: true });
      HY.state.backendHealth = { ok: !!res.ok, db: !!res.db, at: Date.now() };
    } catch (e) {
      HY.state.backendHealth = { ok: false, db: false, error: e.message, at: Date.now() };
    }
    return HY.state.backendHealth;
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
  HY.modal = function (opts) {
    const o = Object.assign({ title: "확인", body: "", confirmLabel: "확인", cancelLabel: "취소", tone: "primary", hideCancel: false, wide: false }, opts || {});
    return new Promise((resolve) => {
      const rootEl = document.getElementById("modal-root");
      rootEl.innerHTML = `
        <div class="modal-backdrop" data-modal-close>
          <div class="modal-card ${o.wide ? "modal-wide" : ""}" role="dialog" aria-modal="true" aria-label="${HY.attr(o.title)}">
            <h3 class="modal-title">${esc(o.title)}</h3>
            <div class="modal-body">${o.body}</div>
            <div class="modal-actions">
              ${o.hideCancel ? "" : `<button type="button" class="btn btn-ghost" data-modal-cancel>${esc(o.cancelLabel)}</button>`}
              <button type="button" class="btn btn-${o.tone === "danger" ? "danger" : "primary"}" data-modal-ok>${esc(o.confirmLabel)}</button>
            </div>
          </div>
        </div>`;
      const close = (result) => {
        rootEl.innerHTML = "";
        document.removeEventListener("keydown", onKey);
        resolve(result);
      };
      const onKey = (ev) => {
        if (ev.key === "Escape") close(false);
      };
      document.addEventListener("keydown", onKey);
      rootEl.querySelector("[data-modal-ok]").addEventListener("click", () => close(true));
      const cancelBtn = rootEl.querySelector("[data-modal-cancel]");
      if (cancelBtn) cancelBtn.addEventListener("click", () => close(false));
      rootEl.querySelector("[data-modal-close]").addEventListener("click", (ev) => {
        if (ev.target === ev.currentTarget) close(false);
      });
      rootEl.querySelector("[data-modal-ok]").focus();
    });
  };
  HY.confirm = HY.modal;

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
  HY.qs = (selector, root) => (root || document).querySelector(selector);
  HY.qsa = (selector, root) => Array.from((root || document).querySelectorAll(selector));
  HY.pill = function (text, tone, iconName) {
    return `<span class="pill pill-${tone || "muted"}">${iconName ? HY.icon(iconName, 13) : ""}${esc(text)}</span>`;
  };
  HY.emptyState = function (iconName, title, body) {
    return `<div class="empty-state"><div class="empty-ico">${HY.icon(iconName || "info", 24)}</div><div><p class="empty-title">${esc(title)}</p>${body ? `<p class="empty-body">${body}</p>` : ""}</div></div>`;
  };
  HY.demoBadge = function (text) {
    return `<span class="badge badge-demo">${esc(text || "가상 시연")}</span>`;
  };

  /* ---------------------------------------------------------------- labels */
  HY.ROLE_LABELS = { worker: "담당 복지사", guardian: "보호자", elder: "어르신", admin: "시연 관리자" };
  HY.ROLE_HOME = { worker: "#/worker", guardian: "#/guardian", elder: "#/elder", admin: "#/admin" };
  HY.ACTIVITY_LABELS = {
    usual: { label: "평소와 비슷함", tone: "ok" },
    less: { label: "평소보다 줄어듦", tone: "warn" },
    forming: { label: "평소 활동을 파악하는 중", tone: "info" },
    unknown: { label: "최근 기록 없음", tone: "muted" },
  };
  HY.COLLECTION_LABELS = {
    ok: { label: "수신 정상", tone: "ok" },
    stale: { label: "수신 끊김", tone: "warn" },
    virtual: { label: "가상 기록", tone: "info" },
    none: { label: "기기 없음", tone: "muted" },
    withdrawn: { label: "동의 철회", tone: "muted" },
  };
  HY.TREND_LABELS = {
    sudden_drop: { label: "급격한 감소", tone: "bad" },
    gradual_decline: { label: "점진적 감소", tone: "warn" },
    stable: { label: "평소 범위", tone: "ok" },
    forming: { label: "기준선 형성 중", tone: "info" },
  };
  HY.LEVEL_LABELS = {
    high: { label: "높음", tone: "bad" },
    watch: { label: "주의", tone: "warn" },
    low: { label: "낮음", tone: "ok" },
  };
  HY.SOURCE_LABELS = {
    slipper: "슬리퍼 실측",
    replay: "공개 데이터 재생",
    virtual: "가상 일별 기록",
  };
  HY.REPORT_LABELS = {
    ok: "괜찮아요",
    sick: "몸이 아파요",
    no_meal: "밥을 못 먹었어요",
    no_sleep: "잠을 못 잤어요",
    lonely: "적적해요",
    hospital: "병원에 가야 해요",
    sos: "긴급 도움 요청",
  };
  HY.VIRTUAL_HISTORY_LABELS = { using: "이용 중", ended: "이용 종료", unknown: "이용 여부 미확인" };
  HY.sourceBadge = function (source) {
    if (!source) return `<span class="badge badge-soft">출처 없음</span>`;
    return `<span class="badge badge-source source-${esc(source)}">${esc(HY.SOURCE_LABELS[source] || source)}</span>`;
  };
  HY.pillFor = function (map, key) {
    const meta = map[key] || { label: key || "—", tone: "muted" };
    return HY.pill(meta.label, meta.tone);
  };
  HY.fmtAge = function (age) {
    return age === null || age === undefined ? "나이 미상" : `${age}세`;
  };

  /* 공공데이터 HTML 엔티티·줄바꿈 정리 (서버 원문을 그대로 보존하되 읽기 쉽게) */
  HY.decodeEntities = function (value) {
    if (value === null || value === undefined) return "";
    return String(value)
      .replace(/&#(\d+);/g, (_, n) => String.fromCharCode(Number(n)))
      .replace(/&#x([0-9a-fA-F]+);/g, (_, n) => String.fromCharCode(parseInt(n, 16)))
      .replace(/&nbsp;/g, " ")
      .replace(/&amp;/g, "&")
      .replace(/&lt;/g, "<")
      .replace(/&gt;/g, ">")
      .replace(/&quot;/g, '"')
      .replace(/&#39;/g, "'")
      .replace(/\r\n?/g, "\n");
  };

  HY.PUBLIC_SOURCE_LABELS = { central: "중앙부처", local: "지자체", provider: "제공기관", facility: "복지시설", meal: "무료급식" };
  HY.GROUP_LABELS = {
    first: { label: "우선 추천", tone: "ok" },
    check: { label: "확인 후 추천", tone: "warn" },
    excluded: { label: "추천 제외", tone: "muted" },
  };
  HY.REQUEST_STATUS_LABELS = {
    help_requested: { label: "도움 요청 접수", tone: "warn" },
    application_in_progress: { label: "신청 진행 중", tone: "info" },
    institution_confirmed: { label: "기관 접수 확인", tone: "ok" },
    service_started: { label: "이용 시작", tone: "ok" },
  };
  HY.CASE_STATUS_LABELS = {
    open: { label: "진행 중", tone: "info" },
    escalated: { label: "미해결 이관", tone: "warn" },
    closed: { label: "종료", tone: "muted" },
    resolved: { label: "해결", tone: "ok" },
  };
  HY.REVIEW_ACTION_LABELS = { approved: "승인", held: "보류", rejected: "반려" };

  /* 예시 모드 상단 고지 (복지사·보호자·관리자 화면 공통) */
  HY.EXAMPLE_NOTICE = "예시 데이터이며 실제 신청이나 알림 전송은 이루어지지 않습니다";
  HY.exampleBanner = function (extra) {
    if (HY.cfg && HY.cfg.exampleMode === false) {
      return `<div class="example-banner" role="note" style="background:#e8f7f3;color:#0b5e53">${HY.icon("link", 16)}<span><strong>실서버 연동</strong> · 신규 백엔드(v3)에 저장된 검토·승인·보호자 신청 결과를 표시합니다${extra ? ` · ${esc(extra)}` : ""}</span></div>`;
    }
    return `<div class="example-banner" role="note">${HY.icon("info", 16)}<span><strong>예시 모드</strong> · ${esc(HY.EXAMPLE_NOTICE)}${extra ? ` · ${esc(extra)}` : ""}</span></div>`;
  };

  /* 실서버 응답을 화면에 안전하게 표시하기 위한 짧은 오류 문구 */
  HY.errorText = function (err) {
    if (!err) return "알 수 없는 오류가 발생했어요.";
    if (err.code === "NETWORK") return "신규 백엔드에 연결할 수 없어요. 서버가 실행 중인지 확인해 주세요.";
    return err.message || "요청을 처리하지 못했어요.";
  };
})();
