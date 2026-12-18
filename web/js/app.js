import { icon } from './icons.js';
import { lineChart, barChart, pressureFootSvg, probBar } from './charts.js';

const app = document.getElementById('app');
const HOME_BY_ROLE = { social_worker: '#/dashboard', elder: '#/elder', guardian: '#/guardian' };

const state = {
  account: null,
  accounts: [],
  accountsError: null,
  route: { name: 'landing', params: {} },
  page: null,
  dashboard: null,
  detail: null,
  elder: null,
  guardian: null,
  welfare: null,
  welfareError: null,
  welfareSelected: new Set(),
  welfarePid: null,
  replayCatalog: null,
  replayStatus: null,
  liveParticipant: 'B',
  realtimePayload: null,
  lastRealtimeAt: null,
  pollError: null,
  pollTimer: null,
  pollInFlight: false,
  pollGen: 0,
  routeSeq: 0,
  drafts: {},
  dash: { search: '', filter: 'all', sort: 'priority' },
  busy: {},
};

const DRAFT = (key, fallback = '') => (Object.prototype.hasOwnProperty.call(state.drafts, key) ? state.drafts[key] : (fallback ?? ''));

function esc(v) {
  return String(v ?? '').replaceAll('&', '&amp;').replaceAll('<', '&lt;').replaceAll('>', '&gt;').replaceAll('"', '&quot;').replaceAll("'", '&#39;');
}
function safeUrl(url) {
  try {
    const u = new URL(String(url), window.location.origin);
    return u.protocol === 'http:' || u.protocol === 'https:' ? u.href : null;
  } catch { return null; }
}
function isNum(v) { return v !== null && v !== undefined && v !== '' && Number.isFinite(Number(v)); }
function fmtInt(v) { return isNum(v) ? Math.round(Number(v)).toLocaleString('ko-KR') : '—'; }
function fmtNum(v, digits = 1) { return isNum(v) ? Number(v).toFixed(digits) : '—'; }
function fmtTime(iso) {
  if (!iso) return '—';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return String(iso);
  return d.toLocaleTimeString('ko-KR', { hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: false });
}
function fmtDateTime(iso) {
  if (!iso) return '—';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return String(iso);
  return d.toLocaleString('ko-KR', { month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hour12: false });
}
function fmtDate(iso) {
  if (!iso) return '—';
  if (/^\d{4}-\d{2}-\d{2}$/.test(String(iso))) return String(iso).replaceAll('-', '.');
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return String(iso);
  return d.toLocaleDateString('ko-KR', { year: 'numeric', month: '2-digit', day: '2-digit' });
}
function shortDate(d) { return String(d || '').slice(5).replace('-', '.'); }
function fmtDecrease(pct) {
  if (!isNum(pct)) return '—';
  const n = Number(pct);
  if (Math.abs(n) < 0.05) return '평소와 같음';
  return n > 0 ? `${n.toFixed(1)}% 적음` : `${Math.abs(n).toFixed(1)}% 많음`;
}
function fmtTrendVsBaseline(pct) {
  if (!isNum(pct)) return '—';
  const n = Number(pct);
  if (Math.abs(n) < 0.05) return '평소 기준선과 비슷';
  return n > 0 ? `평소 기준선보다 ${n.toFixed(1)}% 낮음` : `평소 기준선보다 ${Math.abs(n).toFixed(1)}% 높음`;
}
function fmtGaitValue(unit, value) {
  if (!isNum(value)) return '—';
  const n = Number(value);
  if (unit === 'ratio') return n.toFixed(3);
  if (unit === 'ms') return `${Math.round(n).toLocaleString('ko-KR')} ms`;
  if (unit === '%') return `${n.toFixed(1)}%`;
  if (unit === '초/일') return `${Math.round(n).toLocaleString('ko-KR')}초`;
  return fmtNum(n, 2);
}
function roleLabel(role) { return { social_worker: '복지사', elder: '어르신', guardian: '보호자' }[role] || role || ''; }
function navForRole(role) { return role === 'social_worker' ? 'dashboard' : role === 'elder' ? 'elder' : 'guardian'; }
function paramsFromQuery(region, keyword, scenario, dataset) {
  return new URLSearchParams({ region, keyword, scenario, dataset }).toString();
}

function toast(message, tone = '') {
  const root = document.getElementById('toast-root');
  if (!root) return;
  const el = document.createElement('div');
  el.className = `toast ${tone || ''}`.trim();
  el.setAttribute('role', 'status');
  el.textContent = message;
  root.appendChild(el);
  setTimeout(() => el.remove(), 4400);
}

async function api(path, opts = {}) {
  const init = { method: opts.method || 'GET', credentials: 'same-origin', headers: {} };
  if (opts.body !== undefined) {
    init.headers['Content-Type'] = 'application/json';
    init.body = JSON.stringify(opts.body);
  }
  let res;
  try { res = await fetch(path, init); }
  catch { throw { status: 0, code: 'network_error', message: '서버에 연결할 수 없습니다. 네트워크를 확인해 주세요.' }; }
  let payload = null;
  const ct = res.headers.get('content-type') || '';
  try { payload = ct.includes('json') ? await res.json() : await res.text(); } catch { payload = null; }
  if (!res.ok) {
    const e = payload && typeof payload === 'object' ? payload : {};
    const inner = e.error && typeof e.error === 'object' ? e.error : {};
    const err = {
      status: res.status,
      code: inner.code || (typeof e.error === 'string' ? e.error : e.code) || `http_${res.status}`,
      message: inner.message || e.message || (res.status === 403 ? '이 작업을 할 권한이 없습니다.' : res.status === 404 ? '요청한 정보를 찾을 수 없습니다.' : res.status >= 500 ? '서버에서 요청을 처리하지 못했습니다.' : '요청을 처리하지 못했습니다.'),
      details: inner.details || e,
    };
    if (res.status === 401 && !opts.noAuthRedirect) handleSessionExpired();
    throw err;
  }
  return payload;
}

function setPollStatus(text) {
  const el = document.getElementById('poll-status');
  if (!el) return;
  if (!text) { el.classList.add('hidden'); el.textContent = ''; }
  else { el.textContent = text; el.classList.remove('hidden'); }
}
function setHTMLIfChanged(el, html) {
  if (!el) return;
  if (el.__lastHTML === html) return;
  el.innerHTML = html;
  el.__lastHTML = html;
}
function setHTMLById(id, html) { setHTMLIfChanged(document.getElementById(id), html); }

function clearPageTimers() {
  for (const id of state.page?.intervals || []) clearInterval(id);
  if (state.page) state.page.intervals = [];
}
function pageInterval(fn, ms) {
  const id = setInterval(fn, ms);
  if (state.page) state.page.intervals.push(id);
  return id;
}
function stopPolling() {
  state.pollGen += 1;
  if (state.pollTimer) clearTimeout(state.pollTimer);
  state.pollTimer = null;
}
function startPolling() {
  stopPolling();
  if (!state.account) return;
  const gen = state.pollGen;
  const tick = async () => {
    if (gen !== state.pollGen || !state.account) return;
    if (!state.pollInFlight) {
      state.pollInFlight = true;
      try {
        const payload = await api('/api/realtime');
        if (gen !== state.pollGen) return;
        state.pollError = null;
        setPollStatus('');
        applyRealtimePayload(payload);
      } catch (err) {
        if (gen !== state.pollGen || err.status === 401) return;
        state.pollError = err;
        setPollStatus(err.status === 403 ? '실시간 상태를 볼 권한이 없습니다. 공유·담당 연결을 확인해 주세요.' : '실시간 연결이 끊겼습니다. 다시 연결하는 중입니다…');
      } finally { state.pollInFlight = false; }
    }
    if (gen === state.pollGen && state.account) state.pollTimer = setTimeout(tick, 1000);
  };
  state.pollTimer = setTimeout(tick, 0);
}
function applyRealtimePayload(payload) {
  state.realtimePayload = payload;
  state.lastRealtimeAt = new Date();
  const page = state.page;
  if (page && typeof page.onRealtime === 'function') {
    try { page.onRealtime(payload); } catch (err) { console.error('realtime update failed', err); }
  }
}
async function fetchRealtimeAndApply() {
  const payload = await api('/api/realtime');
  state.pollError = null;
  setPollStatus('');
  applyRealtimePayload(payload);
  return payload;
}

/* ---------- route + shell ---------- */
function parseRoute() {
  const raw = window.location.hash.replace(/^#\/?/, '');
  const parts = raw.split('/').filter(Boolean).map((p) => { try { return decodeURIComponent(p); } catch { return p; } });
  if (!parts.length) return { name: 'landing', params: {} };
  if (parts[0] === 'dashboard') return { name: 'dashboard', params: {} };
  if (parts[0] === 'elder') return { name: 'elder', params: {} };
  if (parts[0] === 'guardian') return { name: 'guardian', params: {} };
  if (parts[0] === 'live') return { name: 'live', params: { id: parts[1] ? parts[1].toUpperCase() : null } };
  if (parts[0] === 'participants' && parts[1]) return { name: 'participants', params: { id: parts[1].toUpperCase(), tab: parts[2] || 'overview' } };
  return { name: 'notfound', params: {} };
}
function navigate(hash, replace = false) {
  if (window.location.hash === hash) { applyRoute(); return; }
  if (replace) { history.replaceState(null, '', hash); applyRoute(); }
  else window.location.hash = hash;
}
function homeHash(account) { return HOME_BY_ROLE[account?.role] || '#/'; }

function brand() {
  return `<a class="brand" href="${state.account ? esc(homeHash(state.account)) : '#/'}"><span class="brand-mark">${icon('footprints')}</span><span>걸음으로 잇는 돌봄</span></a>`;
}
function navLinks(role, pid) {
  const items = [];
  if (role === 'social_worker') {
    items.push(['dashboard', '#/dashboard', '대시보드'], ['live', '#/live', '실시간 슬리퍼']);
  } else if (role === 'elder') {
    items.push(['elder', '#/elder', '오늘의 안부']);
    if (pid) items.push(['detail', `#/participants/${encodeURIComponent(pid)}`, '내 기록']);
  } else if (role === 'guardian') {
    items.push(['guardian', '#/guardian', '오늘의 안부']);
    if (pid) items.push(['detail', `#/participants/${encodeURIComponent(pid)}`, '변화 기록']);
  }
  return items;
}
function topbarHTML(active) {
  const a = state.account;
  if (!a) return '';
  const pid = a.participant_id || (Array.isArray(a.guardian_of) ? a.guardian_of[0] : null);
  const links = navLinks(a.role, pid).map(([key, href, label]) => `<a href="${esc(href)}" class="${active === key ? 'active' : ''}" ${active === key ? 'aria-current="page"' : ''}>${esc(label)}</a>`).join('');
  return `<header class="topbar"><div class="topbar-inner">${brand()}<nav class="nav" aria-label="주요 메뉴">${links}</nav>
    <div class="topbar-user"><span class="user-chip"><span class="user-dot"></span>${esc(a.display_name || a.id)} <span class="muted">· ${esc(roleLabel(a.role))}</span></span><button class="btn ghost small" data-action="logout">로그아웃</button></div>
  </div></header>`;
}
function appShell(content, active) {
  return `<div class="app-shell">${topbarHTML(active)}<div id="poll-status" class="alert red hidden" role="status" style="max-width:1180px;margin:12px auto 0;"></div>${content}</div>`;
}
function loadingBlock(text = '불러오는 중입니다…') {
  return `<div class="loading-block"><div class="spinner" aria-hidden="true"></div><span>${esc(text)}</span></div>`;
}
function renderErrorPage(title, message, opts = {}) {
  const a = state.account;
  const content = `<section class="page narrow"><div class="card"><div class="card-title">${esc(title)}</div><p class="card-sub mt-8">${esc(message)}</p><div class="form-actions"><a class="btn" href="${a ? esc(homeHash(a)) : '#/'}">${a ? '내 화면으로' : '로그인 화면으로'}</a>${opts.retry ? '<button class="btn ghost" data-action="retry-page">다시 시도</button>' : ''}</div></div></section>`;
  app.innerHTML = a ? appShell(content, navForRole(a.role)) : `<div class="landing">${content}</div>`;
}

function loadingLanding() {
  app.innerHTML = `<div class="landing"><div class="loading-block">${loadingBlock('시연 계정을 불러오는 중입니다…')}</div></div>`;
}

function accountPanelHTML() {
  if (state.accountsError) {
    return `<div class="alert red"><div><strong>시연 계정을 불러오지 못했습니다.</strong><p>${esc(state.accountsError)}</p><button class="btn ghost small mt-8" data-action="reload-accounts">다시 불러오기</button></div></div>`;
  }
  if (!state.accounts.length) return `<div class="empty-state"><strong>표시할 시연 계정이 없습니다.</strong><span>잠시 후 다시 시도해 주세요.</span></div>`;
  const groups = [
    ['social_worker', '복지사', '담당 A·B·C의 오늘과 우선순위, 상담·복지 연계를 확인합니다.'],
    ['elder', '어르신', '오늘 내 걸음과 상태를 큰 글씨로 보고, 안부를 알려주세요.'],
    ['guardian', '보호자', '어르신의 평소와 달라진 점을 확인하고 복지사에게 응답합니다.'],
  ];
  return groups.map(([role, title, desc]) => {
    const list = state.accounts.filter((a) => a.role === role);
    if (!list.length) return '';
    return `<div class="account-group"><div class="account-group-title">${esc(title)} <span class="muted">— ${esc(desc)}</span></div><div class="account-buttons">${list.map((a) => {
      const busy = !!state.busy[`login:${a.id}`];
      return `<button class="account-btn" data-action="login" data-account="${esc(a.id)}" ${busy ? 'disabled' : ''}><strong>${esc(a.display_name || a.id)}</strong><span>${esc(a.title || roleLabel(a.role))}</span></button>`;
    }).join('')}</div></div>`;
  }).join('');
}

function renderLanding() {
  const steps = [
    ['01', '스마트 슬리퍼가 평소 보행을 기록합니다', '뒤꿈치와 발볼 4개 압력 지점, 좌우 IMU 12채널'],
    ['02', '사람마다 다른 기준선과 변화를 살핍니다', '28일 개인 기준선 · Z · CUSUM · 보행 특징'],
    ['03', '보호자와 복지사가 함께 확인합니다', '안부 응답 · 상담 기록 · 가상 복지자원 연계'],
  ];
  const accountHTML = accountPanelHTML();
  app.innerHTML = `<div class="landing">
    <header class="landing-top">${brand()}<span class="pill gray">가상 시연 · 공개 전 점검용</span></header>
    <section class="landing-hero">
      <div>
        <span class="hero-eyebrow">${icon('heart')} 지역사회 돌봄을 잇는 스마트 슬리퍼</span>
        <h1 class="hero-title">평소의 걸음을 기억하고,<br><em>변화</em>를 먼저 알아챕니다.</h1>
        <p class="hero-copy">매일의 걸음은 사람마다 다릅니다. 같은 1,550걸음도 누군가에게는 평소이고, 누군가에게는 평소의 절반입니다. 개인의 기준선에서 출발해 보호자와 복지사가 먼저 안부를 묻도록 돕습니다.</p>
        <div class="hero-note">${icon('info', 'icon')} 이 화면의 A·B·C와 모든 걸음·상담·복지 기록은 <strong>가상 시연 자료</strong>입니다. 의료 진단이나 실제 낙상 감지를 대신하지 않으며, 실제 전화·문자·푸시·119 신고를 실행하지 않습니다.</div>
      </div>
      <div class="hero-visual" aria-label="서비스 흐름">
        <div class="hero-visual-title">돌봄이 이어지는 세 단계</div>
        <div class="hero-steps">${steps.map(([n, t, s]) => `<div class="hero-step"><div class="hero-step-num">${n}</div><div><strong>${esc(t)}</strong><span>${esc(s)}</span></div></div>`).join('')}</div>
        <div class="row mt-16" style="position:relative"><span class="pill">${icon('wifi')} 1초 실시간 확인</span><span class="pill gray">${icon('shield')} 외부 API 호출 0회</span></div>
      </div>
    </section>
    <section class="hero-feature-grid">
      <div class="feature-card">${icon('slipper')}<h3>지금의 상태를 구분해서</h3><p>“세션 없음”, “움직임 확인 중”, “현재 서 있어요”를 서로 다른 상태로 보여드립니다. 압력은 실제로 부착된 뒤꿈치·발볼 두 지점만 표현합니다.</p></div>
      <div class="feature-card">${icon('chart')}<h3>점수 대신 근거를</h3><p>개인 기준선과 관측 품질, 규칙 근거를 함께 보여드립니다. 근거가 없는 항목은 점수로 채우지 않고 합산을 보류합니다.</p></div>
      <div class="feature-card">${icon('users')}<h3>세 사람이 같은 기록을</h3><p>어르신은 큰 글씨로 안부를 알리고, 보호자는 달라진 점을 확인하며, 복지사는 상담과 복지 연계를 기록합니다.</p></div>
    </section>
    <section class="accounts-section">
      <div class="section-heading"><div><h2>시연 계정으로 둘러보기</h2><p>역할을 선택하면 그 역할의 화면으로 바로 이동합니다. 계정별로 세션이 분리됩니다.</p></div><span class="pill outline">${icon('lock')} 계정은 모두 가상입니다</span></div>
      <div class="account-panel" id="account-panel">${accountHTML}</div>
    </section>
    <footer class="landing-footer">걸음으로 잇는 돌봄 · 가상 시연 프로토타입 · 서버의 모든 판정은 규칙·통계·학습 모델 기반이며 의료적 진단이 아닙니다.</footer>
  </div>`;
}

/* ---------- fall (가상 낙상 의심 시연) ---------- */
function fallStatusLabel(status) {
  return { fall_suspected: '낙상 의심 상황 발생', awaiting_elder_check: '본인 안부 확인 대기', elder_ok: '본인 괜찮음 응답', elder_help_requested: '본인 도움 요청', awaiting_guardian_check: '보호자 확인 대기', handed_to_social_worker: '담당 복지사 인계', social_worker_acknowledged: '담당자 접수', completed: '처리 완료' }[status] || status || '상태 확인 중';
}
function fallStatusHelp(status, role) {
  const map = {
    awaiting_elder_check: { elder: '괜찮으신가요? 아래 큰 버튼으로 알려주세요.', guardian: '어르신 본인의 응답을 기다리는 중입니다.', social_worker: '어르신 본인의 응답을 기다리고 있습니다. 응답이 없으면 보호자 확인 단계로 넘어갑니다.' },
    awaiting_guardian_check: { elder: '보호자에게 확인을 부탁드렸어요. 잠시만 기다려 주세요.', guardian: '어르신 본인 응답이 없어 보호자 확인을 요청드립니다. 상황을 확인해 주세요.', social_worker: '보호자의 확인을 기다리고 있습니다. 필요하면 담당 복지사로 직접 인계할 수 있습니다.' },
    handed_to_social_worker: { elder: '담당 복지사 선생님께 도움을 요청했어요.', guardian: '담당 복지사에게 인계되었습니다.', social_worker: '인계된 시연 이벤트입니다. 접수한 뒤 상황을 확인해 주세요.' },
    social_worker_acknowledged: { elder: '담당 복지사 선생님이 확인하고 있어요.', guardian: '담당 복지사가 접수해 확인 중입니다.', social_worker: '접수했습니다. 상황을 확인한 뒤 처리 완료해 주세요.' },
    elder_ok: { elder: '괜찮다고 전했어요.', guardian: '어르신이 괜찮다고 응답했습니다.', social_worker: '본인이 괜찮다고 응답했습니다. 확인 후 처리 완료해 주세요.' },
    fall_suspected: { elder: '상황을 확인하고 있어요.', guardian: '상황을 확인하고 있어요.', social_worker: '시연 이벤트가 발생했습니다.' },
  };
  return (map[status] && map[status][role]) || '가상 낙상 의심 시연 이벤트입니다.';
}
function handoffReasonLabel(reason) {
  return { elder_help_request: '본인 도움 요청', elder_timeout_no_guardian: '본인 응답 시간 초과 · 보호자 없음', guardian_timeout: '보호자 응답 시간 초과', guardian_unavailable: '보호자 확인 불가', guardian_request_review: '보호자 확인 요청', manual_social_worker_handoff: '복지사 수동 인계', completed_by_social_worker: '복지사 처리 완료', demo_reset: '시연 초기화' }[reason] || reason || '—';
}
function fallResponseLabel(type) {
  return { ok: '괜찮음', need_help: '도움 필요', help_request: '도움 요청', request_review: '확인 요청' }[type] || type || '—';
}
function activeFall(fe) { return !!(fe && fe.event_id && fe.is_active !== false && fe.status !== 'completed' && fe.status !== 'normal'); }

function fallBannerHTML(fe, ctx = {}) {
  if (!activeFall(fe)) return '';
  const role = ctx.role || state.account?.role;
  const eid = esc(fe.event_id);
  const pid = fe.participant_id || ctx.participantId || '';
  const name = ctx.name || '';
  const remaining = fe.remaining_response_seconds;
  const countdownHidden = remaining === null || remaining === undefined;
  let responder = '';
  let actions = '';

  if (role === 'elder') {
    if (fe.status === 'awaiting_elder_check' && !fe.elder_response) {
      responder = `<div class="urgent-actions">
        <button class="btn large" data-action="fall-elder-respond" data-event-id="${eid}" data-response="ok">${icon('check_circle')} 괜찮아요</button>
        <button class="btn large danger" data-action="fall-elder-respond" data-event-id="${eid}" data-response="help_request">${icon('phone')} 도움이 필요해요</button>
      </div><p class="tiny muted mt-8">이 버튼은 시연 화면에만 응답합니다. 실제 응급 호출이나 외부 연락을 보내지 않습니다.</p>`;
    }
  } else if (role === 'guardian') {
    if (fe.status === 'awaiting_guardian_check' && !fe.guardian_response) {
      const dkey = `fall_msg_${fe.event_id}`;
      responder = `<div class="field mt-16"><label for="fall-msg-${eid}">상황을 간단히 적어 주세요 (선택)</label>
        <textarea id="fall-msg-${eid}" class="textarea" data-draft="${esc(dkey)}" placeholder="예: 오전에 통화했을 때는 괜찮으셨어요.">${esc(DRAFT(dkey, ''))}</textarea></div>
        <div class="guardian-response-buttons">
          <button class="btn" data-action="fall-guardian-respond" data-event-id="${eid}" data-response="ok">괜찮으신 것 같아요</button>
          <button class="btn amber" data-action="fall-guardian-respond" data-event-id="${eid}" data-response="request_review">확인이 필요해 보여요</button>
          <button class="btn danger" data-action="fall-guardian-respond" data-event-id="${eid}" data-response="need_help">도움이 필요해 보여요</button>
        </div><p class="tiny muted mt-8">한 번만 응답할 수 있으며, 응답은 담당 복지사에게 전달됩니다.</p>`;
    }
  } else if (role === 'social_worker') {
    const btn = (action, label, cls = '') => `<button class="btn ${cls}" data-action="${action}" data-event-id="${eid}" data-participant="${esc(pid)}">${esc(label)}</button>`;
    if (['fall_suspected', 'awaiting_elder_check', 'awaiting_guardian_check'].includes(fe.status)) actions += btn('fall-handoff', '담당 복지사로 직접 인계', 'amber');
    if (fe.status === 'handed_to_social_worker') actions += btn('fall-ack', '접수하기', 'danger');
    if (fe.status === 'social_worker_acknowledged' || fe.status === 'elder_ok') actions += btn('fall-complete', '처리 완료');
    actions += `<button class="btn ghost" data-action="fall-reset" data-participant="${esc(pid)}">시연 초기화</button>`;
  }

  const meta = [
    ['대상', `${name || pid} (${pid})`],
    ['현재 단계', fe.status_label || fallStatusLabel(fe.status)],
    ['발생 시각', fmtDateTime(fe.occurred_at)],
    ['인계 사유', fe.handoff_reason ? handoffReasonLabel(fe.handoff_reason) : (fe.acknowledged_at ? '접수됨' : '—')],
  ];
  if (fe.elder_response) meta.push(['본인 응답', `${fallResponseLabel(fe.elder_response.response_type)} · ${fmtTime(fe.elder_response.responded_at)}${fe.elder_response.message ? ` · ${fe.elder_response.message}` : ''}`]);
  if (fe.guardian_response) meta.push(['보호자 응답', `${fallResponseLabel(fe.guardian_response.response_type)} · ${fmtTime(fe.guardian_response.responded_at)}${fe.guardian_response.message ? ` · ${fe.guardian_response.message}` : ''}`]);

  return `<div class="urgent-banner mt-16" data-fall-banner="${eid}" role="region" aria-label="가상 낙상 의심 시연">
    <div class="row between" style="align-items:flex-start">
      <div><div class="eyebrow">${icon('alert')} 가상 낙상 의심 시연 · 실제 낙상 감지 아님</div><h2>${esc(fe.status_label || fallStatusLabel(fe.status))}</h2></div>
      <span class="countdown ${countdownHidden ? 'hidden' : ''}" data-countdown-for="${eid}">${icon('clock')} ${countdownHidden ? '' : `${Math.max(0, Math.ceil(Number(remaining)))}초 남음`}</span>
    </div>
    <p>${esc(fallStatusHelp(fe.status, role))}</p>
    <div class="fall-meta-grid">${meta.map(([k, v]) => `<div class="fall-meta"><span>${esc(k)}</span><strong>${esc(v)}</strong></div>`).join('')}</div>
    ${responder}
    ${actions ? `<div class="urgent-actions">${actions}</div>` : ''}
    <div class="fall-history"><span>이벤트 ${eid} · 시연용 타이머(실제 운영 기준으로 확정하지 않음) · 실제 전화·문자·푸시·119 신고를 실행하지 않습니다. 기존 활동량 상담 건과 별개입니다.</span></div>
  </div>`;
}

function updateFallZone(el, fe, ctx) {
  if (!el) return;
  if (!activeFall(fe)) {
    if (el.__sig !== 'none') { el.innerHTML = ''; el.__sig = 'none'; }
    return;
  }
  const sig = JSON.stringify([fe.event_id, fe.status, fe.updated_at, fe.guardian_response, fe.elder_response, fe.handoff_reason, fe.acknowledged_at, fe.completed_at]);
  if (el.__sig !== sig) {
    el.innerHTML = fallBannerHTML(fe, ctx);
    el.__sig = sig;
  }
  el.querySelectorAll('[data-countdown-for]').forEach((span) => {
    if (fe.remaining_response_seconds === null || fe.remaining_response_seconds === undefined) {
      span.classList.add('hidden');
    } else {
      span.classList.remove('hidden');
      span.innerHTML = `${icon('clock')} ${Math.max(0, Math.ceil(Number(fe.remaining_response_seconds)))}초 남음`;
    }
  });
}

/* ---------- polling / session ---------- */
function handleSessionExpired() {
  if (!state.account) {
    if (window.location.hash && window.location.hash !== '#/') window.location.hash = '#/';
    else if (!document.getElementById('account-panel') && !state.busy) { state.routeSeq += 1; state.page = null; renderLanding(); }
    return;
  }
  stopPolling();
  clearPageTimers();
  state.routeSeq += 1;
  state.account = null;
  state.page = null;
  state.dashboard = null;
  state.detail = null;
  state.elder = null;
  state.guardian = null;
  state.realtimePayload = null;
  state.welfare = null;
  state.welfareError = null;
  state.welfareSelected = new Set();
  state.drafts = {};
  state.replayStatus = null;
  state.replayCatalog = null;
  state.busy = {};
  state.dash = { search: '', filter: 'all', sort: 'priority' };
  toast('세션이 만료되었습니다. 다시 로그인해 주세요.', 'warn');
  if (window.location.hash && window.location.hash !== '#/') window.location.hash = '#/';
  else renderLanding();
}

function applyRoleRealtime(payload, role) {
  if (!payload || payload.role !== role) return null;
  return payload;
}

/* ---------- social worker dashboard ---------- */
function swRealtimeFor(pid) {
  if (!state.realtimePayload || state.realtimePayload.role !== 'social_worker') return { snapshot: null, fall: null };
  const p = (state.realtimePayload.participants || []).find((x) => x.participant_id === pid);
  return { snapshot: p?.realtime || null, fall: p?.fall_event || null, name: p?.display_name || '' };
}
function dashParticipants() { return state.dashboard?.participants || []; }
function openCaseOf(p) { return p?.case && p.case.is_open ? p.case : null; }
function priorityRank(p) {
  const id = p.participant?.id;
  const fe = swRealtimeFor(id).fall;
  const today = p.today || {};
  const c = openCaseOf(p);
  if (activeFall(fe)) return 0;
  if (today.activity_signal || (c && c.cause === 'activity_decline')) return 1;
  if (today.device_check || (c && c.cause === 'device_missing')) return 2;
  return 3;
}
function priorityLabel(rank) { return ['긴급 도움', '안부 확인', '기기 확인', '평소 관찰'][rank] || '평소 관찰'; }
function priorityTone(rank) { return ['red', 'amber', 'amber', 'gray'][rank] || 'gray'; }
function filteredDashboardParticipants() {
  const q = (state.dash.search || '').trim().toLowerCase();
  const filter = state.dash.filter || 'all';
  const sort = state.dash.sort || 'priority';
  let list = dashParticipants().map((p) => ({ p, rank: priorityRank(p) }));
  list = list.filter(({ p, rank }) => {
    const today = p.today || {};
    const c = openCaseOf(p);
    const id = String(p.participant?.id || '');
    if (filter === 'urgent' && rank !== 0) return false;
    if (filter === 'activity' && !(rank === 1 || today.activity_signal || (c && c.is_open && c.cause === 'activity_decline'))) return false;
    if (filter === 'device' && !(today.device_check || (c && c.is_open && c.cause === 'device_missing'))) return false;
    if (filter === 'normal' && rank !== 3) return false;
    if (!q) return true;
    const hay = [id, p.participant?.display_name, today.activity_status, today.reason, today.next_action, c?.status_label, c?.cause_label, priorityLabel(rank)].filter(Boolean).join(' ').toLowerCase();
    return hay.includes(q);
  });
  const dec = (p) => (isNum(p.today?.decrease_rate_pct) ? Number(p.today.decrease_rate_pct) : -Infinity);
  if (sort === 'decrease') list.sort((a, b) => dec(b.p) - dec(a.p) || a.rank - b.rank || String(a.p.participant?.id).localeCompare(String(b.p.participant?.id)));
  else if (sort === 'name') list.sort((a, b) => String(a.p.participant?.id).localeCompare(String(b.p.participant?.id)));
  else list.sort((a, b) => a.rank - b.rank || dec(b.p) - dec(a.p) || String(a.p.participant?.id).localeCompare(String(b.p.participant?.id)));
  return list;
}

function participantRowHTML(p) {
  const id = String(p.participant?.id || '');
  const name = p.participant?.display_name || `참여자 ${id}`;
  const today = p.today || {};
  const c = openCaseOf(p);
  const rt = swRealtimeFor(id);
  const fall = rt.fall;
  const rank = priorityRank(p);
  const stepsText = today.steps === null || today.steps === undefined ? '관측 없음' : `${fmtInt(today.steps)}걸음`;
  let pills = '';
  if (activeFall(fall)) pills += `<span class="pill red">${icon('alert')} 낙상 시연: ${esc(fall.status_label || '')}</span>`;
  pills += `<span class="pill ${priorityTone(rank)}">${esc(priorityLabel(rank))}</span>`;
  if (c) pills += `<span class="pill ${c.status === 'guardian_pending' ? 'amber' : c.status === 'guardian_responded' ? 'blue' : 'green'}">${esc(c.status_label || c.cause_label || '상담 진행')}</span>`;
  if (today.device_check) pills += `<span class="pill amber">기기 확인</span>`;
  if (rt.fall && activeFall(rt.fall)) pills += '';
  const dec = fmtDecrease(today.decrease_rate_pct);
  const baseStr = isNum(today.m) ? `${fmtInt(today.m)}걸음` : '기준선 형성 중';
  return `<article class="participant-card ${activeFall(fall) ? 'fall' : ''}" data-participant-card="${esc(id)}">
    <div class="name-col">
      <a class="person-name" href="#/participants/${encodeURIComponent(id)}">${esc(name)}</a>
      <div class="person-meta">참여자 ${esc(id)} · 가상 시연 · 공유 ${p.participant?.sharing_active ? '활성' : '비활성'}</div>
      <div class="status-stack">${pills}</div>
    </div>
    <div>
      <div class="metric-k">오늘 걸음</div>
      <div class="metric-v big">${today.steps === null || today.steps === undefined ? '—' : fmtInt(today.steps)}${today.steps === null || today.steps === undefined ? '' : '<span class="metric-sub"> 걸음</span>'}</div>
      <div class="metric-sub">${esc(today.observation_quality || '관측 정보 없음')}${today.observation_quality && today.observation_quality !== '유효' ? '' : ''}</div>
    </div>
    <div>
      <div class="metric-k">개인 기준선 · 평소와 비교</div>
      <div class="metric-v">${baseStr}</div>
      <div class="metric-sub">${esc(dec)}${isNum(today.decrease_rate_pct) ? '' : ' · ' + esc(today.activity_status || '')}</div>
    </div>
    <div class="reason-col">
      <div class="reason-text"><strong>${esc(today.activity_status || '상태 없음')}</strong> — ${esc(today.reason || '표시할 판정 사유가 없습니다.')}</div>
      <div class="metric-sub">다음 행동: ${esc(today.next_action || '—')}</div>
    </div>
    <div class="action-col action-buttons">
      <a class="btn secondary small" href="#/participants/${encodeURIComponent(id)}">상세 보기</a>
      ${c ? `<a class="btn small" href="#/participants/${encodeURIComponent(id)}/consult">상담 이어가기</a>` : `<a class="btn small" href="#/participants/${encodeURIComponent(id)}">기록 열기</a>`}
      <a class="btn ghost small" href="#/live/${encodeURIComponent(id)}">실시간</a>
    </div>
  </article>`;
}

function renderDashListHTML() {
  const list = filteredDashboardParticipants();
  if (!dashParticipants().length) return `<div class="card empty-state"><strong>표시할 참여자가 없습니다.</strong><span>담당 참여자 배정을 확인해 주세요.</span></div>`;
  if (!list.length) return `<div class="card empty-state"><strong>조건에 맞는 참여자가 없습니다.</strong><span>검색어나 필터를 바꿔 보세요.</span></div>`;
  return `<div class="tiny muted" style="margin-bottom:8px">${list.length}명 표시 · 우선순위는 낙상 시연 진행 → 활동 확인 신호·활동 상담 → 기기 확인 → 평소 관찰 순으로 정렬합니다. 점수 순위가 아닙니다.</div><div class="participant-list">${list.map((x) => participantRowHTML(x.p)).join('')}</div>`;
}

function dashStatsHTML() {
  const ps = dashParticipants();
  const active = [];
  for (const p of ps) {
    const id = p.participant?.id;
    const fe = swRealtimeFor(id).fall;
    if (activeFall(fe)) active.push({ p, fe });
  }
  const activityCheck = ps.filter((p) => { const t = p.today || {}; const c = openCaseOf(p); return t.activity_signal || (c && c.cause === 'activity_decline'); }).length;
  const guardianPending = ps.filter((p) => openCaseOf(p)?.status === 'guardian_pending').length;
  const deviceCheck = ps.filter((p) => p.today?.device_check).length;
  const cards = [
    ['footprints', '총 참여자', ps.length, '담당 가상 참여자'],
    ['heart', '안부 확인 필요', activityCheck, '활동 신호·진행 상담'],
    ['message', '보호자 응답 대기', guardianPending, '상담 건 기준'],
    ['wifi', '기기 확인', deviceCheck, '연속 결측 기준'],
    ['alert', '긴급 도움', active.length, '가상 낙상 시연 진행'],
  ];
  return `<div class="stat-grid">${cards.map(([ic, label, val, note], i) => `<div class="stat-card ${i === 4 && active.length ? 'alerting pulse' : ''}"><div class="stat-label">${icon(ic)} ${esc(label)}</div><div class="stat-value mono">${fmtInt(val)}</div><div class="stat-note">${esc(note)}</div></div>`).join('')}</div>`;
}

function renderDashFallsHTML() {
  const banners = [];
  for (const p of dashParticipants()) {
    const id = p.participant?.id;
    const fe = swRealtimeFor(id).fall;
    if (activeFall(fe)) banners.push(fallBannerHTML(fe, { role: 'social_worker', name: p.participant?.display_name, participantId: id }));
  }
  return banners.join('');
}
function renderDashActionsHTML() {
  const pA = dashParticipants().find((p) => p.participant?.id === 'A');
  const fallA = swRealtimeFor('A').fall;
  const anyActive = dashParticipants().some((p) => activeFall(swRealtimeFor(p.participant?.id).fall));
  return `<button class="btn ghost small" data-action="dashboard-refresh">${icon('activity')} 새로고침</button>
    ${pA && !activeFall(fallA) ? `<button class="btn secondary small" data-action="fall-trigger" data-participant="A">${icon('alert')} 가상 낙상 시연 시작 (A)</button>` : ''}
    ${anyActive ? `<button class="btn ghost small" data-action="fall-reset" data-participant="A">A 시연 초기화</button>` : ''}`;
}

function dashInsightHTML() {
  const ps = dashParticipants();
  const byId = Object.fromEntries(ps.map((p) => [p.participant?.id, p]));
  const a = byId.A;
  const b = byId.B;
  let compareCopy = '오늘의 걸음 수와 개인 기준선을 나란히 보여드립니다. 같은 걸음 수라도 사람마다 기준선이 다릅니다.';
  if (a && b && isNum(a.today?.steps) && isNum(b.today?.steps) && a.today.steps === b.today.steps && isNum(a.today?.m) && isNum(b.today?.m)) {
    if (a.today.m !== b.today.m) compareCopy = `A와 B는 오늘 모두 ${fmtInt(a.today.steps)}걸음이지만, 개인 기준선은 ${fmtInt(a.today.m)}걸음과 ${fmtInt(b.today.m)}걸음으로 다릅니다. 같은 걸음 수도 사람마다 다른 의미를 가집니다.`;
    else compareCopy = `A와 B는 오늘 모두 ${fmtInt(a.today.steps)}걸음이고 기준선도 ${fmtInt(a.today.m)}걸음으로 같습니다.`;
  }
  const maxRef = Math.max(1, ...ps.flatMap((p) => [Number(p.today?.steps) || 0, Number(p.today?.m) || 0]));
  const items = ps.map((p) => {
    const t = p.today || {};
    const id = String(p.participant?.id || '');
    const width = isNum(t.steps) ? Math.max(0, Math.min(100, (Number(t.steps) / Math.max(1, Number(t.m) || maxRef)) * 100)) : 0;
    const steps = isNum(t.steps) ? fmtInt(t.steps) : '—';
    return `<div class="same-step-item ${t.activity_signal ? 'alert' : ''}">
      <div class="row between"><h4>${esc(p.participant?.display_name || id)}</h4><span class="pill ${priorityTone(priorityRank(p))}">${esc(priorityLabel(priorityRank(p)))}</span></div>
      <div class="same-step-big">${steps}<span class="small muted"> 걸음</span></div>
      <div class="mini-bar"><i style="width:${width.toFixed(1)}%"></i></div>
      <div class="metric-sub">평소 기준선 ${isNum(t.m) ? `${fmtInt(t.m)}걸음` : '형성 중'} · ${esc(fmtDecrease(t.decrease_rate_pct))}${t.observation_quality && t.steps === null ? ` · ${esc(t.observation_quality)}` : ''}</div>
    </div>`;
  }).join('');
  const rubric = state.dashboard?.score_rubric;
  const notes = (state.dashboard?.notifications || []).slice(0, 5);
  return `<div class="card">
      <div class="card-title">같은 걸음, 다른 기준</div>
      <p class="card-sub">${esc(compareCopy)}</p>
      <div class="same-steps mt-12">${items}</div>
    </div>
    <div class="card">
      <div class="card-title">점수 대신, 근거를 봅니다</div>
      <p class="card-sub">${esc(rubric?.total_display || '근거가 충분하지 않으면 점수를 합산하지 않습니다.')}</p>
      <div class="kv-list">${(rubric?.items || []).map((it) => `<div class="kv-row"><span>${esc(it.label)} · ${esc(it.weight)}점</span><span>${esc(it.status)}</span></div>`).join('')}</div>
      <p class="tiny muted mt-8">${esc(rubric?.note || '')}</p>
    </div>
    <div class="card">
      <div class="card-title">알림</div>
      ${notes.length ? `<div class="timeline-list">${notes.map((n) => `<div class="timeline-item"><span class="timeline-dot ${n.kind === 'fall' ? 'red' : 'amber'}"></span><div><strong>${esc(n.message || n.kind || '알림')}</strong><div class="tiny muted">${esc(fmtDateTime(n.created_at))}</div></div></div>`).join('')}</div>` : `<p class="card-sub mt-8">새로 도착한 알림이 없습니다.</p>`}
    </div>`;
}

function renderDashboard() {
  const demo = state.dashboard?.demo || {};
  const demoLabel = demo.label || '가상 시연';
  app.innerHTML = appShell(`<section class="page">
    <div class="page-head">
      <div><h1>오늘의 돌봄 대시보드</h1><p class="sub">${esc(demoLabel)} 기준 · ${esc(demo.note || '모든 인물·걸음 수·응답은 가상 시연 자료입니다.')}</p></div>
      <div class="row" id="dash-actions"></div>
    </div>
    <div id="dash-fall"></div>
    <div id="dash-stats" class="mt-16"></div>
    <div class="two-col mt-16">
      <div class="chart-stack">${dashInsightHTML()}</div>
      <div class="card soft">
        <div class="card-title">오늘의 우선순위</div>
        <p class="card-sub">점수 순위가 아니라, 실제로 기록된 신호와 상태를 바탕으로 확인 순서를 정리합니다.</p>
        <div class="kv-list">
          <div class="kv-row"><span>긴급 도움</span><span>가상 낙상 시연 진행</span></div>
          <div class="kv-row"><span>안부 확인</span><span>활동 감소 신호·활동 상담</span></div>
          <div class="kv-row"><span>기기 확인</span><span>연속 결측 · 활동 판정과 분리</span></div>
          <div class="kv-row"><span>평소 관찰</span><span>현재 별도 신호 없음</span></div>
        </div>
        <p class="tiny muted mt-12">상세 화면에서 개인 기준선·7/28일 추세·보행 특징·상담과 복지 연계를 확인할 수 있습니다.</p>
      </div>
    </div>
    <div class="toolbar">
      <input class="input search" type="search" data-dash-search placeholder="이름·참여자 ID·상태·사유 검색" aria-label="참여자 검색" value="${esc(state.dash.search)}" />
      <select class="select" data-dash-filter aria-label="상태 필터">
        <option value="all" ${state.dash.filter === 'all' ? 'selected' : ''}>전체 참여자</option>
        <option value="urgent" ${state.dash.filter === 'urgent' ? 'selected' : ''}>긴급 도움(낙상 시연)</option>
        <option value="activity" ${state.dash.filter === 'activity' ? 'selected' : ''}>안부 확인 필요</option>
        <option value="device" ${state.dash.filter === 'device' ? 'selected' : ''}>기기 확인</option>
        <option value="normal" ${state.dash.filter === 'normal' ? 'selected' : ''}>평소 관찰</option>
      </select>
      <select class="select" data-dash-sort aria-label="정렬">
        <option value="priority" ${state.dash.sort === 'priority' ? 'selected' : ''}>우선순위순</option>
        <option value="decrease" ${state.dash.sort === 'decrease' ? 'selected' : ''}>걸음 감소 큰 순</option>
        <option value="name" ${state.dash.sort === 'name' ? 'selected' : ''}>이름순</option>
      </select>
    </div>
    <div id="dash-list"></div>
    <p class="footer-note">${esc(demoLabel)} · 공유 동의가 활성인 가상 참여자만 표시합니다. 점수·등급은 근거가 없으면 산정하지 않으며, 보행만으로 질환·복지 위기를 확정하지 않습니다.</p>
  </section>`, 'dashboard');
  updateDashZones();
}
function updateDashZones() {
  if (state.page?.name !== 'dashboard') return;
  setHTMLById('dash-actions', renderDashActionsHTML());
  setHTMLById('dash-fall', renderDashFallsHTML());
  setHTMLById('dash-stats', dashStatsHTML());
  setHTMLById('dash-list', renderDashListHTML());
}
async function refreshDashboardAll() {
  const [dash, rt] = await Promise.all([api('/api/dashboard'), api('/api/realtime')]);
  state.dashboard = dash;
  if (dash.account) state.account = dash.account;
  state.realtimePayload = rt;
  state.pollError = null;
  setPollStatus('');
  if (state.page?.name === 'dashboard') renderDashboard();
}
async function loadDashboardPage(token) {
  state.page = { name: 'dashboard', intervals: [], onRealtime: () => { if (state.page?.name === 'dashboard') updateDashZones(); } };
  state.dash = { search: '', filter: 'all', sort: 'priority' };
  app.innerHTML = appShell(loadingBlock('대시보드를 불러오는 중입니다…'), 'dashboard');
  try {
    const dash = await api('/api/dashboard');
    if (token !== state.routeSeq) return;
    state.dashboard = dash;
    if (dash.account) state.account = dash.account;
    renderDashboard();
    startPolling();
  } catch (err) {
    if (token !== state.routeSeq || err.status === 401) return;
    renderErrorPage('대시보드를 불러오지 못했습니다', err.message, { retry: true });
  }
}

/* ---------- common case progress ---------- */
function caseStatusStep(status) {
  return { guardian_pending: 0, guardian_responded: 1, social_worker_confirmed: 2, consult_saved: 3, recontact_planned: 4 }[status] ?? -1;
}
function caseChips(status, withLabels = true) {
  const steps = [['guardian_pending', '보호자 응답 대기'], ['guardian_responded', '보호자 응답 도착'], ['social_worker_confirmed', '복지사 확인'], ['consult_saved', '상담 저장'], ['recontact_planned', '재연락 예정']];
  const idx = caseStatusStep(status);
  if (idx < 0) return '';
  return steps.map(([k, label], i) => `<span class="step-chip ${i < idx ? 'done' : i === idx ? 'current' : ''}" title="${esc(label)}">${withLabels ? esc(label) : `${i + 1}`}</span>`).join('');
}
function elderResponseLabel(type) { return { ok: '괜찮아요', need_help: '조금 도움이 필요해요', help_request: '담당 복지사에게 도움 요청' }[type] || type || '응답'; }

/* ---------- elder home ---------- */
function elderDailyHeadline(today) {
  const s = today?.activity_status;
  return { '평소 범위': '오늘은 평소처럼 지내고 계세요', '안부 확인': '오늘 안부를 확인하고 싶어요', '하락 관찰': '오늘은 조금 지켜보고 있어요', '판정 보류': '오늘은 아직 판단하기 어려워요', '형성 중': '평소 걸음을 알아가는 중이에요' }[s] || s || '오늘의 상태를 살피고 있어요';
}
function elderCurrentHTML(rt, ov) {
  const today = ov?.today || {};
  const steps = isNum(today.steps) ? fmtInt(today.steps) : '—';
  const hasRealtime = !!rt;
  const headline = hasRealtime ? (rt.display?.label || rt.connection_label || '상태를 확인하고 있어요') : elderDailyHeadline(today);
  let sub = '';
  if (hasRealtime) {
    const bits = [rt.connection_label, rt.quality_label, rt.display?.model_label].filter(Boolean);
    sub = bits.join(' · ') || '실시간 상태를 확인하고 있어요.';
    if (rt.source === 'simul_public_replay') sub += ' · SIMUL 공개 데이터(IMU 전용)를 재생 중이에요.';
  } else if (!isNum(today.steps)) {
    sub = `${today.reason || '오늘의 관측 기록이 아직 없어요.'} 지금은 슬리퍼가 실시간으로 연결되어 있지 않아요.`;
  } else {
    sub = `${today.reason || ''} 지금은 슬리퍼가 실시간으로 연결되어 있지 않아요. 오늘의 일별 기록을 보여드려요.`;
  }
  const conn = hasRealtime ? (rt.connection_label || '—') : '연결 없음';
  const last = hasRealtime && rt.last_packet_at ? fmtTime(rt.last_packet_at) : '—';
  const quality = today.observation_quality || '—';
  return `<div class="card-title">오늘의 상태</div>
    <div class="state-label" data-elder-headline>${esc(headline)}</div>
    <p class="state-sub">${esc(sub)}</p>
    ${hasRealtime ? `<div class="row mt-8"><span class="pill ${rt.connection_status === 'connected' ? '' : 'amber'}">${icon('wifi')} ${esc(rt.connection_label || rt.connection_status || '연결 상태')}</span><span class="pill gray">${esc(rt.source_label || rt.source || '')}</span>${rt.calibration?.label ? `<span class="pill outline">${esc(rt.calibration.label)}</span>` : ''}</div>` : `<div class="alert blue mt-12">${icon('info')} <div>지금은 실시간 슬리퍼 세션이 없어요. 이는 “오늘 걸음이 0”이라는 뜻이 아니며, 오늘의 일별 기록은 ${esc(quality)} 상태입니다.</div></div>`}
    <div class="elder-grid">
      <div class="elder-info"><div class="k">오늘 걸음</div><div class="v elder-steps" style="font-size:clamp(38px,7vw,58px)">${steps}${isNum(today.steps) ? '<small>걸음</small>' : ''}</div></div>
      <div class="elder-info"><div class="k">평소 기준선</div><div class="v">${isNum(today.m) ? `${fmtInt(today.m)}걸음` : '아직 만드는 중'}</div></div>
      <div class="elder-info"><div class="k">평소와 비교</div><div class="v">${isNum(today.steps) ? esc(fmtDecrease(today.decrease_rate_pct)) : '오늘 기록 없음'}</div></div>
      <div class="elder-info"><div class="k">오늘 관측</div><div class="v">${esc(quality)}</div></div>
      <div class="elder-info"><div class="k">슬리퍼 연결</div><div class="v">${esc(conn)}</div></div>
      <div class="elder-info"><div class="k">마지막 측정</div><div class="v">${esc(last)}</div></div>
    </div>
    ${rt?.pending_inference ? `<div class="alert blue mt-12">${icon('clock')} <div>양발의 패킷 도착 시각을 맞추는 중이에요. 새 판정은 잠시 보류됩니다.</div></div>` : ''}`;
}
function updateElderRealtimeZones(payload) {
  if (state.page?.name !== 'elder') return;
  const p = payload && payload.role === 'elder' ? payload : null;
  const rt = p?.realtime || null;
  const fe = p?.fall_event || null;
  const ov = state.elder;
  const pid = ov?.account?.participant_id || ov?.participant?.id;
  updateFallZone(document.getElementById('elder-fall-zone'), fe, { role: 'elder', name: ov?.participant?.display_name, participantId: pid });
  setHTMLById('elder-current', elderCurrentHTML(rt, ov));
}
function renderElderPage() {
  const ov = state.elder;
  const pid = ov?.account?.participant_id || ov?.participant?.id || '';
  const name = ov?.participant?.display_name || ov?.account?.display_name || '어르신';
  const today = ov?.today || {};
  const my = [...(ov?.my_responses || [])].sort((a, b) => String(a.created_at || '').localeCompare(String(b.created_at || '')));
  const last = my[my.length - 1];
  const draftKey = `elder_msg_${pid}`;
  const checkIn = ov?.check_in_question || '오늘 하루는 어떠셨나요?';
  app.innerHTML = appShell(`<section class="elder-page">
    <div class="elder-greeting"><div class="hero-eyebrow">${icon('heart')} ${esc(ov?.demo?.label || '가상 시연')}</div><h1>${esc(name)}님, 안녕하세요</h1><p>오늘의 걸음과 상태를 큰 글씨로 보여드려요.</p></div>
    <div id="elder-fall-zone"></div>
    <div class="elder-main" id="elder-current"></div>

    <div class="card elder-checkin">
      <div class="card-title">오늘 안부를 알려주세요</div>
      <p class="card-sub" style="font-size:17px">${esc(checkIn)}</p>
      ${ov?.case ? `<div class="alert amber mt-12">${icon('info')} <div><strong>${esc(ov.case.cause_label || '확인')} · ${esc(ov.case.status_label || '')}</strong><br>${esc(today.next_action || '')}</div></div>` : `<p class="small ink-soft mt-8">지금 확인 중인 상담은 없어요. 그래도 몸이 불편하거나 도움이 필요하면 아래 버튼으로 알려주세요.</p>`}
      ${last ? `<div class="alert ${last.response_type === 'ok' ? 'green' : 'blue'} mt-12">${icon('check_circle')} <div><strong>최근에 “${esc(last.response_label || elderResponseLabel(last.response_type))}”라고 알려주셨어요.</strong><div class="tiny">${esc(fmtDateTime(last.created_at))}${last.message ? ` · ${esc(last.message)}` : ''}</div></div></div>` : ''}
      <div class="field mt-16"><label for="elder-msg">하고 싶은 말이 있으면 적어 주세요 (선택)</label><textarea id="elder-msg" class="textarea" data-draft="${esc(draftKey)}" placeholder="예: 어젯밤에 잠을 잘 못 잤어요.">${esc(DRAFT(draftKey, ''))}</textarea></div>
      <div class="checkin-actions">
        <button class="btn large" data-action="elder-respond" data-response="ok">${icon('check_circle')} 괜찮아요</button>
        <button class="btn large amber" data-action="elder-respond" data-response="need_help">${icon('heart')} 조금 도움이 필요해요</button>
        <button class="btn large secondary full" data-action="elder-respond" data-response="help_request">${icon('phone')} 담당 복지사에게 도움 요청</button>
      </div>
      <p class="tiny muted mt-12">버튼을 누르면 담당 복지사에게 시연 알림이 전달됩니다. 실제 전화·문자·119 신고는 하지 않습니다.</p>
    </div>
    <p class="footer-note">${esc(ov?.demo?.label || '가상 시연')} · ${esc(ov?.demo?.source || '가상 일별 입력')} · 이 화면의 기록은 가상 시연 자료이며 의료 진단이 아닙니다.</p>
  </section>`, 'elder');
  updateElderRealtimeZones(state.realtimePayload);
  startPolling();
}
async function loadElderPage(token) {
  state.page = { name: 'elder', intervals: [], onRealtime: (payload) => updateElderRealtimeZones(payload) };
  app.innerHTML = appShell(loadingBlock('오늘의 안부를 불러오는 중입니다…'), 'elder');
  try {
    const ov = await api('/api/elder/overview');
    if (token !== state.routeSeq) return;
    if (ov.account) state.account = ov.account;
    state.elder = ov;
    renderElderPage();
  } catch (err) {
    if (token !== state.routeSeq || err.status === 401) return;
    renderErrorPage('오늘의 안부를 불러오지 못했습니다', err.message, { retry: true });
  }
}
async function refreshElderAll() {
  const [ov, rt] = await Promise.all([api('/api/elder/overview'), api('/api/realtime')]);
  if (ov.account) state.account = ov.account;
  state.elder = ov;
  state.realtimePayload = rt;
  state.pollError = null;
  setPollStatus('');
  if (state.page?.name === 'elder') renderElderPage();
}

/* ---------- guardian home ---------- */
function guardianRealtimeHTML(rt) {
  if (!rt) {
    return `<div class="card"><div class="card-title">지금 슬리퍼 상태</div><p class="card-sub mt-8">지금은 실시간으로 연결된 슬리퍼가 없어요. 이는 오늘 걸음이 없다는 뜻이 아니며, 오늘의 일별 기록은 위 요약을 봐 주세요.</p><p class="tiny muted mt-8">실시간 세션은 연결되면 1초마다 자동으로 갱신됩니다.</p></div>`;
  }
  return `<div class="card">
    <div class="row between"><div class="card-title">지금 슬리퍼 상태</div><span class="pill ${rt.connection_status === 'connected' ? '' : 'amber'}">${icon('wifi')} ${esc(rt.connection_label || rt.connection_status || '연결 상태')}</span></div>
    <div class="metric-v big mt-8" style="font-size:25px">${esc(rt.display?.label || rt.connection_label || '확인 중')}</div>
    <div class="metric-sub">${esc(rt.quality_label || '')}${rt.measurement_active ? ' · 측정 중' : ' · 측정 중 아님'} · 마지막 패킷 ${rt.last_packet_at ? esc(fmtTime(rt.last_packet_at)) : '—'}</div>
    <div class="row mt-8"><span class="pill gray">${esc(rt.source_label || rt.source || '')}</span></div>
    ${rt.source === 'simul_public_replay' ? `<p class="tiny muted mt-8">SIMUL 공개 데이터 재생 중 — IMU 전용으로 압력·걸음 수는 제공되지 않습니다.</p>` : ''}
    <p class="tiny muted mt-8">${esc(rt.source_note || '')}</p>
  </div>`;
}
function guardianAlertHTML(gs) {
  const s = gs.summary || {};
  const c = gs.case;
  const steps = isNum(s.today_steps) ? `${fmtInt(s.today_steps)}걸음` : '오늘 걸음 기록 없음';
  const base = isNum(s.baseline_m) ? `평소 기준선 ${fmtInt(s.baseline_m)}걸음` : '기준선 형성 중';
  if (s.activity_signal || (c && c.cause === 'activity_decline')) {
    return `<div class="alert amber">${icon('activity')} <div><strong>평소와 다른 활동 변화가 보여요.</strong><br>${esc(steps)} · ${esc(base)} · ${esc(fmtDecrease(s.decrease_rate_pct))}<br><span class="small">${esc(s.reason || '')}</span></div></div>`;
  }
  if (s.device_check || (c && c.cause === 'device_missing')) {
    return `<div class="alert amber">${icon('wifi_off')} <div><strong>기기 연결을 확인해 주세요.</strong><br><span class="small">${esc(s.reason || '')}</span><br><span class="small">${esc(s.next_action || '')}</span></div></div>`;
  }
  if (!isNum(s.today_steps)) {
    return `<div class="alert amber">${icon('info')} <div><strong>오늘 기록을 확인할 수 없어요.</strong><br><span class="small">${esc(s.reason || s.observation_quality || '')}</span></div></div>`;
  }
  return `<div class="alert green">${icon('check_circle')} <div><strong>오늘은 평소와 비슷한 흐름이에요.</strong><br>${esc(steps)} · ${esc(base)} · ${esc(fmtDecrease(s.decrease_rate_pct))}<br><span class="small">${esc(s.reason || '')}</span></div></div>`;
}
function guardianCaseHTML(gs) {
  const c = gs.case;
  const s = gs.summary || {};
  if (!c) {
    return `<div class="card"><div class="card-title">보호자 확인 요청</div><p class="card-sub mt-8">지금은 확인을 요청받은 상담 건이 없어요. 어르신의 평소 흐름은 위 요약에서 계속 볼 수 있습니다.</p></div>`;
  }
  const my = (gs.my_responses || []).find((r) => r.case_id === c.id);
  const canRespond = c.status === 'guardian_pending' && !my;
  const draftKey = `guardian_msg_${c.id}`;
  return `<div class="card">
    <div class="row between"><div class="card-title">보호자 확인 요청</div><span class="pill ${c.status === 'guardian_pending' ? 'amber' : c.status === 'guardian_responded' ? 'blue' : 'green'}">${esc(c.status_label || c.cause_label || '')}</span></div>
    <p class="card-sub">${esc(s.guardian_check_in || '오늘 어르신의 식사나 외출에 평소와 다른 점이 있으셨나요?')}</p>
    <div class="small ink-soft mt-8">${esc(c.cause_label || '')} · ${esc(c.trigger_date || '')} 발생${c.review_required ? ' · 복지사 검토 필요' : ''}</div>
    ${my ? `<div class="alert green mt-12">${icon('check_circle')} <div><strong>${esc(my.response_label || fallResponseLabel(my.response_type))}</strong><div class="small">${esc(my.message || '')}</div><div class="tiny">${esc(fmtDateTime(my.created_at))}</div></div></div>` : ''}
    ${canRespond ? `<div class="field mt-12"><label for="guardian-msg-${esc(c.id)}">전하실 말씀 (선택)</label><textarea id="guardian-msg-${esc(c.id)}" class="textarea" data-draft="${esc(draftKey)}" placeholder="예: 어제보다 걸음이 줄어 걱정됩니다. 확인 부탁드려요.">${esc(DRAFT(draftKey, ''))}</textarea></div>
      <div class="guardian-response-buttons">
        <button class="btn" data-action="guardian-respond" data-case="${esc(c.id)}" data-response="ok">괜찮아 보여요</button>
        <button class="btn amber" data-action="guardian-respond" data-case="${esc(c.id)}" data-response="request_review">걱정돼요 · 복지사 확인 부탁드려요</button>
        <button class="btn ghost" data-action="guardian-respond" data-case="${esc(c.id)}" data-response="decline_sharing">공유를 중단할게요</button>
      </div>
      <p class="tiny muted mt-8">상담 건 응답에는 별도 마감 시간이 없습니다. 응답은 한 번만 기록할 수 있고, 복지사가 확인할 때까지 기다릴 수 있어요.</p>` : `<p class="card-sub mt-8">현재 단계는 “${esc(c.status_label || '')}”입니다. 추가 응답이 필요하지 않습니다.</p>`}
    <p class="tiny muted mt-8">${esc(s.guardian_check_in ? '질문은 오늘의 안부 확인용입니다.' : '')}</p>
  </div>`;
}
function guardianStatusHTML(gs) {
  const c = gs.case;
  const s = gs.summary || {};
  return `<div class="card">
    <div class="card-title">복지사 확인·인계 상태</div>
    ${c ? `<div class="case-progress">${caseChips(c.status, true)}</div><p class="card-sub mt-8">현재 단계: <strong>${esc(c.status_label || '')}</strong></p>` : `<p class="card-sub mt-8">진행 중인 상담 건이 없습니다.</p>`}
    <p class="small ink-soft mt-8">${esc(s.next_action || '')}</p>
    <p class="tiny muted mt-8">보호자 화면에는 동의된 요약과 내가 보낸 응답만 표시됩니다. 상담 원문과 내부 근거는 표시하지 않습니다.</p>
  </div>`;
}
function guardianHistoryHTML(gs) {
  const list = [...(gs.my_responses || [])].sort((a, b) => String(b.created_at || '').localeCompare(String(a.created_at || '')));
  return `<div class="card"><div class="card-title">내가 보낸 응답</div>
    ${list.length ? `<div class="timeline-list">${list.map((r) => `<div class="timeline-item"><span class="timeline-dot ${r.response_type === 'ok' ? '' : 'amber'}"></span><div><strong>${esc(r.response_label || fallResponseLabel(r.response_type))}</strong><div class="small ink-soft">${esc(r.message || '')}</div><div class="tiny muted">${esc(fmtDateTime(r.created_at))}</div></div></div>`).join('')}</div>` : `<p class="card-sub mt-8">아직 보낸 응답이 없습니다.</p>`}
  </div>`;
}
function updateGuardianRealtimeZones(payload) {
  if (state.page?.name !== 'guardian') return;
  const p = payload && payload.role === 'guardian' ? payload : null;
  const rt = p?.realtime || null;
  const fe = p?.fall_event || null;
  const gs = state.guardian;
  const pid = gs?.participant?.id;
  updateFallZone(document.getElementById('guardian-fall-zone'), fe, { role: 'guardian', name: gs?.participant?.display_name, participantId: pid });
  setHTMLById('guardian-rt-zone', guardianRealtimeHTML(rt));
}
function renderGuardianPage() {
  const gs = state.guardian;
  const pid = gs?.participant?.id || '';
  const s = gs?.summary || {};
  const name = gs?.participant?.display_name || '어르신';
  app.innerHTML = appShell(`<section class="mobile-page guardian-page">
    <div class="page-head">
      <div><div class="hero-eyebrow">${icon('heart')} 보호자 화면 · ${esc(gs?.demo?.label || '가상 시연')}</div><h1>${esc(name)}</h1><p class="sub">평소와 달라진 점을 먼저 알려드려요. 필요한 순간에 복지사와 함께 확인합니다.</p></div>
      <a class="btn ghost small" href="#/participants/${encodeURIComponent(pid)}">변화 기록 자세히</a>
    </div>
    <div id="guardian-fall-zone"></div>
    <div class="guardian-hero">
      <div class="k">오늘의 어르신</div>
      <h2>${esc(name)}</h2>
      <p>${esc(s.observation_quality || '')} · ${esc(s.activity_status || '')} · 공유 동의 ${gs?.participant?.sharing_active ? '활성' : '비활성'}</p>
      <div class="metric-row">
        <div class="metric-box"><span>오늘 걸음</span><strong>${isNum(s.today_steps) ? fmtInt(s.today_steps) : '—'}</strong></div>
        <div class="metric-box"><span>평소 기준선</span><strong>${isNum(s.baseline_m) ? fmtInt(s.baseline_m) : '—'}</strong></div>
        <div class="metric-box"><span>평소와 비교</span><strong>${isNum(s.today_steps) ? esc(fmtDecrease(s.decrease_rate_pct)) : '기록 없음'}</strong></div>
      </div>
    </div>
    <div class="mt-16">${guardianAlertHTML(gs)}</div>
    <div id="guardian-rt-zone"></div>
    ${guardianCaseHTML(gs)}
    ${guardianStatusHTML(gs)}
    ${guardianHistoryHTML(gs)}
    <div class="form-actions"><a class="btn secondary" href="#/participants/${encodeURIComponent(pid)}">7일·28일 흐름과 기준선 보기</a></div>
    <p class="footer-note">${esc(gs?.push_note || '실제 푸시는 보내지 않습니다. 시연 계정에서만 확인합니다.')} · 마지막 관측일 ${esc(s.last_observation_date || '—')} · 이 화면은 가상 시연 자료이며 의료 진단이 아닙니다.</p>
  </section>`, 'guardian');
  updateGuardianRealtimeZones(state.realtimePayload);
  startPolling();
}
async function loadGuardianPage(token) {
  state.page = { name: 'guardian', intervals: [], onRealtime: (payload) => updateGuardianRealtimeZones(payload) };
  app.innerHTML = appShell(loadingBlock('보호자 화면을 불러오는 중입니다…'), 'guardian');
  try {
    const gs = await api('/api/guardian/summary');
    if (token !== state.routeSeq) return;
    if (gs.account) state.account = gs.account;
    state.guardian = gs;
    renderGuardianPage();
  } catch (err) {
    if (token !== state.routeSeq || err.status === 401) return;
    const msg = err.status === 403 ? (err.message || '공유 동의가 비활성화되어 이 화면을 볼 수 없습니다.') : err.message;
    renderErrorPage(err.status === 403 ? '공유된 기록을 볼 수 없습니다' : '보호자 화면을 불러오지 못했습니다', msg, { retry: err.status !== 403 });
  }
}
async function refreshGuardianAll() {
  const [gs, rt] = await Promise.all([api('/api/guardian/summary'), api('/api/realtime')]);
  if (gs.account) state.account = gs.account;
  state.guardian = gs;
  state.realtimePayload = rt;
  state.pollError = null;
  setPollStatus('');
  if (state.page?.name === 'guardian') renderGuardianPage();
}

/* ---------- participant detail ---------- */
function signalRuleLabel(rule) { return { rapid_drop: '빠른 감소(rapid drop)', cumulative_decline: '점진적 감소(cumulative decline)' }[rule] || rule; }
function declinePatternText(pattern) {
  return {
    rapid_drop: '빠른 감소 — 하루 걸음이 개인 기준선보다 크게 낮아진 패턴입니다.',
    cumulative_decline: '점진적 감소 — 하루하루의 하락이 누적되어 CUSUM에 쌓인 패턴입니다.',
    mixed: '빠른 감소와 점진적 감소가 함께 나타난 패턴입니다.',
  }[pattern] || '아직 뚜렷한 하락 패턴이 없거나 판정 전입니다.';
}
function gaitStatusLabel(status) {
  return { unconfirmed: '미관측', forming: '기준선 형성 중', ready: '기준선 준비됨', hold_zero_spread: '변동 없음 · 판정 보류', value_only_threshold_unconfirmed: '값만 제공 · 실측 임계 미확정', change_watch_demo: '변화 관찰(시연 기준)', within_usual_range_demo: '평소 범위(시연 기준)', no_current: '현재 값 없음', source_excluded: '이 출처는 제외' }[status] || status || '상태 없음';
}
function gaitStatusTone(status) {
  if (status === 'unconfirmed' || status === 'forming' || status === 'no_current' || status === 'source_excluded') return 'gray';
  if (status === 'change_watch_demo') return 'amber';
  return 'green';
}
function observationStatusLabel(stateName) { return { valid: '유효', missing: '데이터 없음', insufficient: '관측 불충분', not_scheduled: '관측 예정 아님' }[stateName] || stateName || '—'; }
function holdReasonLabel(reason) {
  return { low_confidence: '낮은 신뢰도', connection_not_connected: '연결 안 됨', measurement_stopped: '측정 중단', wear_not_confirmed: '착용 미확인', wear_not_worn: '미착용', calibration_required: '보정 필요', sensor_missing: '센서 누락', insufficient_window: '입력 창 불충분', sensor_sync_mismatch: '좌우 센서 시각 불일치', model_disagreement: '모델 간 의견 불일치', model_rule_conflict: '모델과 압력 규칙 불일치', unit_mismatch: '단위 불일치', feature_contract_mismatch: '특징 계약 불일치', model_not_connected: '모델 미연결', peer_packet_timeout: '반대발 패킷 대기 시간 초과', peer_packet_wait: '반대발 패킷 대기 중' }[reason] || reason || '보류';
}
function detailNarrative(d) {
  const l = d.baseline?.latest || {};
  const name = d.name || '참여자';
  if (!isNum(l.steps)) {
    let title = `${name}님은 오늘 걸음 기록이 없어 활동량을 판정하지 않았습니다.`;
    if (l.device_check) title = `${name}님은 오늘 걸음 기록이 없어 기기 확인이 필요합니다.`;
    else if (l.activity_status === '판정 보류' || l.observation_quality === '관측 불충분') title = `${name}님은 오늘 관측이 충분하지 않아 판정을 보류했습니다.`;
    const deviceNote = l.device_check ? ' 결측은 활동량 감소와 별개로 관리되며, 기기 연결·착용 상태를 확인해야 합니다.' : '';
    return { title, body: `${l.reason || '오늘 유효한 일별 관측이 없습니다.'}${deviceNote}${l.next_action ? ` 다음 행동: ${l.next_action}.` : ''} 이 설명은 규칙 기반 요약이며 의료 진단이 아닙니다.` };
  }
  const baseText = isNum(l.m) ? `개인 기준선 ${fmtInt(l.m)}걸음` : '아직 기준선을 형성하는 중';
  if (l.activity_signal) {
    const rules = (l.signal_rules || []).map(signalRuleLabel).join(', ');
    const title = isNum(l.m)
      ? `${name}님은 오늘 ${fmtInt(l.steps)}걸음으로 ${baseText}보다 ${fmtDecrease(l.decrease_rate_pct)} 상태입니다.`
      : `${name}님은 오늘 ${fmtInt(l.steps)}걸음으로 ${baseText}입니다.`;
    const body = `${l.reason || ''}${rules ? ` 감지된 규칙: ${rules}.` : ''}${l.next_action ? ` 다음 행동은 “${l.next_action}”입니다.` : ''} 이는 개인 기준선과 규칙에 기반한 활동 변화 신호이며 의료 진단이 아닙니다.`;
    return { title, body };
  }
  if (!isNum(l.m)) {
    return { title: `${name}님은 오늘 ${fmtInt(l.steps)}걸음을 기록했고, 개인 기준선을 형성하고 있습니다.`, body: `${l.reason || ''}${l.next_action ? ` 다음 행동: ${l.next_action}.` : ''} 기준선이 충분히 쌓이기 전에는 하락 여부를 단정하지 않습니다.` };
  }
  return { title: `${name}님은 오늘 ${fmtInt(l.steps)}걸음으로 ${baseText} 범위에서 관측되고 있습니다.`, body: `${l.reason || ''}${l.next_action ? ` 다음 행동: ${l.next_action}.` : ''} 이 설명은 규칙 기반 요약이며 의료 진단이 아닙니다.` };
}
function trendCardHTML(label, t) {
  if (!t) return `<div class="mini-metric"><div class="k">${esc(label)}</div><div class="v">—</div></div>`;
  return `<div class="mini-metric">
    <div class="k">최근 ${esc(label)} 평균</div>
    <div class="v">${isNum(t.mean_steps_per_valid_day) ? `${fmtInt(t.mean_steps_per_valid_day)}걸음` : '—'}</div>
    <div class="s">유효 ${fmtInt(t.valid_days)}일 / 달력 ${fmtInt(t.calendar_days)}일 · 결측 ${fmtInt(t.missing_days)} · 불충분 ${fmtInt(t.insufficient_days)}</div>
    <div class="s">${esc(fmtTrendVsBaseline(t.change_rate_pct))} · 활동 신호 ${fmtInt(t.activity_signal_days)}일</div>
  </div>`;
}
function detailBaselineChartHTML(d) {
  const days = d.daily?.days || [];
  if (!days.length) return `<div class="empty-state small">표시할 일별 기록이 없습니다.</div>`;
  const labels = days.map((x) => shortDate(x.date));
  const stepsPts = days.map((x) => ({ x: shortDate(x.date), y: isNum(x.steps) ? Number(x.steps) : null }));
  const mPts = days.map((x) => ({ x: shortDate(x.date), y: isNum(x.m) ? Number(x.m) : null }));
  return lineChart([
    { name: '일별 걸음 수', color: '#1d5b47', points: stepsPts },
    { name: '개인 기준선 M', color: '#b56e2c', points: mPts, dashed: true },
  ], { labels, width: 680, height: 250, includeZero: true, maxXLabels: 7, showLegend: true, title: '일별 걸음 수와 개인 기준선' });
}

function detailHeroHTML(d) {
  const l = d.baseline?.latest || {};
  const pid = d.pid;
  const info = d.participantInfo || {};
  return `<div class="detail-hero">
    <div class="eyebrow">오늘의 돌봄 요약 · ${esc(l.date || '—')} · 가상 시연</div>
    <h2>${esc(d.name || `참여자 ${pid}`)}</h2>
    <p>참여자 ${esc(pid)} · ${info.is_virtual === false ? '실측 참여자' : '가상 참여자'} · 공유 ${info.sharing_active ? '활성' : '비활성'} · 참여 동의 ${info.participation_consent === false ? '없음' : '있음'}</p>
    <div class="hero-steps">${isNum(l.steps) ? fmtInt(l.steps) : '—'}<small>걸음</small></div>
    <div class="hero-kpis">
      <div class="hero-kpi"><span>평소 기준선 M</span><strong>${isNum(l.m) ? `${fmtInt(l.m)}걸음` : '형성 중'}</strong></div>
      <div class="hero-kpi"><span>평소와 비교</span><strong>${isNum(l.steps) ? esc(fmtDecrease(l.decrease_rate_pct)) : '판정 보류'}</strong></div>
      <div class="hero-kpi"><span>관찰 품질</span><strong>${esc(l.observation_quality || '—')}</strong></div>
    </div>
  </div>`;
}
function observationCardHTML(d) {
  const os = d.baseline?.observation_status || {};
  const qc = os.quality_counts || {};
  const showDevice = os.device_check || os.missing_streak > 0;
  return `<div class="card">
    <div class="card-title">관측 품질과 결측</div>
    <div class="row mt-8"><span class="pill ${os.collection_state === 'valid' ? '' : 'amber'}">${esc(os.latest_observation_quality || observationStatusLabel(os.collection_state))}</span>${os.device_check ? '<span class="pill red">기기 확인 필요</span>' : ''}<span class="pill gray">${esc(os.latest_result_status || '')}</span></div>
    ${showDevice ? `<div class="alert amber mt-8">${icon('wifi_off')} <div><strong>기기 확인이 필요한 상태입니다.</strong><br><span class="small">달력상 연속 결측 ${fmtInt(os.missing_streak)}일 · 활동량 감소 신호와 별개로 관리됩니다.</span></div></div>` : ''}
    <div class="kv-list">
      <div class="kv-row"><span>유효 / 결측 / 불충분 / 예정 아님</span><span>${fmtInt(qc.valid)} / ${fmtInt(qc.missing)} / ${fmtInt(qc.insufficient)} / ${fmtInt(qc.not_scheduled)}일</span></div>
      <div class="kv-row"><span>마지막 관측일</span><span>${esc(os.last_observation_date || '—')}</span></div>
      <div class="kv-row"><span>마지막 유효 관측일</span><span>${esc(os.last_valid_observation_date || '—')}</span></div>
      ${os.daily_quality ? `<div class="kv-row"><span>센서 일별 유효성</span><span>${esc(os.daily_quality)}${os.daily_quality_reason_code ? ` (${esc(os.daily_quality_reason_code)})` : ''}</span></div>` : ''}
    </div>
    <p class="tiny muted mt-8">${esc(os.source_note || '')}</p>
  </div>`;
}
function detailCaseBriefHTML(d) {
  const c = d.caseDetail;
  if (!c) {
    return `<div class="card"><div class="card-title">상담·복지 연계</div><p class="card-sub mt-8">현재 열린 상담 건이 없습니다. 활동량 감소 신호가 생기면 상담 건이 만들어지고, 이곳에서 보호자 응답 확인·상담 저장·복지 연계를 진행할 수 있습니다.</p></div>`;
  }
  const gc = c.case || {};
  const gr = c.guardian_response;
  const cons = c.consultation;
  const ev = c.welfare_evidence || [];
  return `<div class="card">
    <div class="row between"><div class="card-title">상담·복지 연계</div><span class="pill ${gc.status === 'guardian_pending' ? 'amber' : gc.status === 'guardian_responded' ? 'blue' : 'green'}">${esc(gc.status_label || '')}</span></div>
    <div class="case-progress">${caseChips(gc.status, true)}</div>
    <div class="kv-list mt-12">
      <div class="kv-row"><span>보호자 응답</span><span>${gr ? `${esc(gr.response_label || fallResponseLabel(gr.response_type))} · ${esc(fmtDateTime(gr.created_at))}` : '아직 없음'}</span></div>
      <div class="kv-row"><span>상담 저장</span><span>${cons ? `저장됨 (v${esc(cons.version)}) · ${esc(fmtDateTime(cons.updated_at))}` : '아직 저장 전'}</span></div>
      <div class="kv-row"><span>복지 근거 연결</span><span>${ev.length ? `${ev.length}건 연결됨` : '아직 연결 전'}</span></div>
      <div class="kv-row"><span>재연락 예정</span><span>${gc.recontact_planned_at ? `예정일 ${esc(fmtDate(cons?.recontact_date || gc.recontact_planned_at))} · 등록 ${esc(fmtDateTime(gc.recontact_planned_at))}` : (cons?.recontact_date ? `상담 희망일 ${esc(fmtDate(cons.recontact_date))} (재연락 등록 전)` : '아직 없음')}</span></div>
    </div>
    <div class="form-actions"><button class="btn secondary small" data-action="detail-tab" data-tab="consult">상담·복지 연계 열기</button></div>
  </div>`;
}

function renderDetailOverview() {
  const d = state.detail;
  const l = d.baseline?.latest || {};
  const nar = detailNarrative(d);
  const trends = d.trends?.trends || d.baseline?.trends || {};
  const role = state.account?.role;
  return `<div class="detail-summary">
      ${detailHeroHTML(d)}
      <div class="card detail-narrative">
        <div class="row"><span class="pill ${l.activity_signal ? 'amber' : isNum(l.steps) ? '' : 'gray'}">${esc(l.result_status || l.activity_status || '요약')}</span>${(l.signal_rules || []).map((r) => `<span class="pill outline">${esc(signalRuleLabel(r))}</span>`).join('')}</div>
        <h3 class="mt-12">${esc(nar.title)}</h3>
        <p>${esc(nar.body)}</p>
        <p class="tiny muted mt-8">설명은 서버가 계산한 개인 기준선·규칙·관측 상태를 그대로 풀어 쓴 것입니다.</p>
      </div>
    </div>
    <div class="detail-grid">
      <div class="card">
        <div class="card-title">최근 30일 걸음 수와 개인 기준선</div>
        <p class="card-sub">실선은 유효한 일별 걸음, 점선은 그 시점의 개인 기준선 M입니다. 결측·불충분일은 선을 잇지 않습니다.</p>
        <div class="mt-12">${detailBaselineChartHTML(d)}</div>
      </div>
      <div class="chart-stack">
        <div class="card">
          <div class="card-title">7일·28일 추세</div>
          <div class="metric-grid" style="grid-template-columns:1fr 1fr">${trendCardHTML('7일', trends['7d'])}${trendCardHTML('28일', trends['28d'])}</div>
          <p class="tiny muted mt-8">평균은 유효 관측일만으로 계산하며, 평소 기준선보다 낮은 정도를 백분율로 표시합니다.</p>
        </div>
        ${observationCardHTML(d)}
      </div>
    </div>
    ${role === 'social_worker' ? `<div class="mt-16">${detailCaseBriefHTML(d)}</div>` : ''}`;
}

function detailZChartHTML(d) {
  const hist = d.anomalies?.history || [];
  if (!hist.length) return `<div class="empty-state small">표시할 이상 탐지 이력이 없습니다.</div>`;
  const labels = hist.map((h) => shortDate(h.date));
  return lineChart([
    { name: 'Modified Z', color: '#365f7c', points: hist.map((h) => ({ x: shortDate(h.date), y: isNum(h.z) ? Number(h.z) : null })) },
  ], { labels, width: 440, height: 200, maxXLabels: 5, showLegend: true, title: 'Modified Z 추이' });
}
function detailCusumChartHTML(d) {
  const hist = d.anomalies?.history || [];
  if (!hist.length) return `<div class="empty-state small">표시할 이상 탐지 이력이 없습니다.</div>`;
  const labels = hist.map((h) => shortDate(h.date));
  return lineChart([
    { name: 'CUSUM S', color: '#b56e2c', points: hist.map((h) => ({ x: shortDate(h.date), y: isNum(h.s) ? Number(h.s) : null })) },
  ], { labels, width: 440, height: 200, maxXLabels: 5, showLegend: true, title: 'CUSUM S 누적 추이' });
}
function detailHourlyHTML(d) {
  const days = d.daily?.days || [];
  const lastDay = days[days.length - 1];
  const hm = lastDay?.hourly_metrics || {};
  const items = Object.keys(hm).map(Number).sort((a, b) => a - b).map((h) => ({ label: `${String(h).padStart(2, '0')}시`, value: isNum(hm[String(h)]) ? Number(hm[String(h)]) : null }));
  if (!items.length || !items.some((x) => x.value !== null)) {
    return `<div class="empty-state small"><strong>시간대별 걸음 수가 없습니다.</strong><span>가상 일별 자료에는 시간대별 걸음이 제공되지 않습니다. 센서 일별 기록이 쌓이면 이곳에 24시간 분포가 표시됩니다.</span></div>`;
  }
  return `<p class="tiny muted">${esc(lastDay?.date || '')} 기준 · 유효한 시간대만 막대로 표시합니다.</p><div class="mt-8">${barChart(items.map((x) => ({ ...x, value: x.value ?? 0, color: x.value === null ? '#ddd6c8' : '#1d5b47' })), { width: 680, height: 220, maxLabels: 24, title: '시간대별 걸음 수' })}</div>`;
}
function detailGaitHTML(d) {
  const stab = d.gait?.stability || {};
  const metrics = stab.metrics || {};
  const entries = Object.entries(metrics);
  const anyMeasured = entries.some(([, m]) => isNum(m.current) || isNum(m.median));
  const basis = stab.threshold_basis;
  const basisText = basis === 'demo_thresholds_unvalidated'
    ? '시연용 잠정 기준으로 표시합니다. 실제 임상 기준으로 검증되지 않았습니다.'
    : basis === 'real_thresholds_unconfirmed'
      ? '실측 값과 변화량만 제공하며, 실측 임계값은 아직 확정되지 않았습니다.'
      : basis === 'source_excluded' ? '이 출처는 보행 안정성 판정에서 제외됩니다.' : '';
  const cards = entries.length ? entries.map(([key, m]) => `<div class="gait-item">
      <div class="row between"><h4>${esc(m.label || key)}</h4><span class="pill ${gaitStatusTone(m.status)}">${esc(gaitStatusLabel(m.status))}</span></div>
      <div class="gait-value">${isNum(m.current) ? esc(fmtGaitValue(m.unit, m.current)) : '미측정'}</div>
      <div class="gait-note">개인 중앙값 ${isNum(m.median) ? esc(fmtGaitValue(m.unit, m.median)) : '—'} · 변화 ${isNum(m.change_pct) ? `${Number(m.change_pct).toFixed(1)}%` : '—'} · Z ${fmtNum(m.modified_z, 2)}<br>유효 관측 ${fmtInt(m.valid_observation_count)}일${m.threshold_applied !== null && m.threshold_applied !== undefined ? ` · 적용 기준 ${esc(JSON.stringify(m.threshold_applied))}` : ''}</div>
    </div>`).join('') : `<div class="empty-state small">표시할 보행 안정성 지표가 없습니다.</div>`;
  return `<div class="card">
      <div class="row between"><div class="card-title">보행 안정성 지표</div><span class="pill ${basis === 'demo_thresholds_unvalidated' ? 'amber' : 'gray'}">${esc(basis || '기준 정보 없음')}</span></div>
      <p class="card-sub">${esc(basisText)} ${anyMeasured ? '' : '현재 이 참여자의 보행 지표는 아직 관측되지 않았습니다.'}</p>
      <div class="gait-grid mt-12">${cards}</div>
      ${!anyMeasured ? `<div class="alert blue mt-12">${icon('info')} <div><strong>보행 지표가 아직 없습니다.</strong><br>가상 일별 자료는 압력 기반 보행 특징을 제공하지 않습니다. 센서 일별 기록이 유효 기준을 통과하면 접지 시간·걸음 간격·비대칭·뒤꿈치→발볼 시간이 여기에 표시됩니다.</div></div>` : ''}
      <p class="tiny muted mt-8">${esc(stab.note || '')}</p>
    </div>`;
}
function detailBaselineMetricsHTML(d) {
  const bm = d.baseline?.baseline_metrics || {};
  const entries = Object.values(bm);
  if (!entries.length) return `<div class="empty-state small">기준선 지표가 없습니다.</div>`;
  return `<div class="metric-grid">${entries.map((m) => `<div class="mini-metric"><div class="k">${esc(m.label || m.metric)}</div><div class="v">${isNum(m.median) ? esc(fmtGaitValue(m.unit, m.median)) : '미관측'}</div><div class="s">${esc(gaitStatusLabel(m.status))}${isNum(m.latest) ? ` · 최근 ${esc(fmtGaitValue(m.unit, m.latest))}` : ''}<br>유효 관측 ${fmtInt(m.valid_observation_count)}일</div></div>`).join('')}</div>`;
}
function detailSignalsHTML(d) {
  const a = d.anomalies || {};
  const signals = a.signals || [];
  const devices = a.device_events || [];
  const sig = signals.length ? `<div class="timeline-list">${[...signals].reverse().map((s) => `<div class="timeline-item"><span class="timeline-dot amber"></span><div><strong>${esc(s.date)} · ${esc(s.result_status || s.activity_status || '활동 신호')}</strong><div class="small ink-soft">${(s.signal_rules || []).map(signalRuleLabel).map(esc).join(', ')} · Z ${fmtNum(s.z, 2)} · S ${fmtNum(s.s, 2)}</div><div class="tiny muted">${esc(s.reason || '')}</div></div></div>`).join('')}</div>` : `<p class="card-sub mt-8">기록된 활동 확인 신호가 없습니다.</p>`;
  const dev = devices.length ? `<div class="timeline-list">${[...devices].reverse().map((x) => `<div class="timeline-item"><span class="timeline-dot red"></span><div><strong>${esc(x.date)} · 기기 확인</strong><div class="small ink-soft">연속 결측 ${fmtInt(x.missing_streak)}일 · ${esc(x.observation_quality || '')}</div><div class="tiny muted">${esc(x.reason || '')}</div></div></div>`).join('')}</div>` : `<p class="card-sub mt-8">기록된 기기 확인 이벤트가 없습니다.</p>`;
  return `<div class="detail-grid">
    <div class="card"><div class="card-title">활동 확인 신호</div><p class="card-sub">활동량 감소 신호만 모읍니다. 기기 결측은 별도로 표시합니다.</p><div class="mt-8">${sig}</div></div>
    <div class="card"><div class="card-title">기기 확인 이벤트</div><p class="card-sub">달력상 연속 결측 2일부터 기기 확인 상태가 됩니다.</p><div class="mt-8">${dev}</div></div>
  </div>`;
}

function renderDetailAnalysis() {
  const d = state.detail;
  const l = d.baseline?.latest || {};
  const an = d.anomalies || {};
  const patterns = (l.signal_rules || []).map(signalRuleLabel);
  return `<div class="card">
      <div class="card-title">오늘의 판정을 풀어보면</div>
      <div class="gait-grid mt-12">
        <div class="gait-item"><h4>빠른 감소 (Modified Z)</h4><div class="gait-value">${fmtNum(l.z, 2)}</div><div class="gait-note">Z 연속 ${fmtInt(l.z_streak)}일 · d ${fmtNum(l.d, 2)} (연속 ${fmtInt(l.d_streak)}일)</div></div>
        <div class="gait-item"><h4>점진적 감소 (CUSUM S)</h4><div class="gait-value">${fmtNum(l.s, 2)}</div><div class="gait-note">누적 하락 통계량 S · 기준선 ${isNum(l.m) ? `${fmtInt(l.m)}걸음` : '형성 중'}</div></div>
        <div class="gait-item"><h4>오늘의 패턴</h4><div class="gait-value" style="font-size:17px">${esc(l.result_status || l.activity_status || '—')}</div><div class="gait-note">${esc(declinePatternText(l.decline_pattern))}${patterns.length ? `<br>감지 규칙: ${patterns.map(esc).join(', ')}` : ''}</div></div>
      </div>
      <p class="small ink-soft mt-12">${esc(l.reason || '')}${l.next_action ? ` 다음 행동: ${esc(l.next_action)}` : ''}</p>
      <p class="tiny muted mt-8">Z·CUSUM 그래프는 각 날짜에 계산된 값을 그대로 표시합니다. 점선 기준선은 서버 판정에만 적용되며 여기서는 값을 시각화만 합니다.</p>
    </div>
    <div class="same-steps mt-16">
      <div class="card"><div class="card-title">Modified Z 추이</div><div class="card-sub">평소 기준선에서 얼마나 벗어났는지 보여주는 강건 표준화 값입니다.</div><div class="mt-12">${detailZChartHTML(d)}</div></div>
      <div class="card"><div class="card-title">CUSUM S 추이</div><div class="card-sub">기준선 아래로 누적된 하락 통계량입니다.</div><div class="mt-12">${detailCusumChartHTML(d)}</div></div>
    </div>
    <div class="card mt-16">
      <div class="card-title">최근 30일 걸음 수와 기준선</div>
      <div class="mt-12">${detailBaselineChartHTML(d)}</div>
    </div>
    <div class="card mt-16">
      <div class="card-title">시간대별 걸음 수</div>
      <div class="mt-8">${detailHourlyHTML(d)}</div>
    </div>
    <div class="mt-16">${detailGaitHTML(d)}</div>
    <div class="detail-grid">
      <div class="card">
        <div class="card-title">개인별 기준선 지표</div>
        <p class="card-sub">값이 없는 지표는 0으로 채우지 않고 “미관측”으로 둡니다. 기준선은 유효 관측 5일 이상부터 형성됩니다.</p>
        <div class="mt-12">${detailBaselineMetricsHTML(d)}</div>
      </div>
      ${observationCardHTML(d)}
    </div>
    ${detailSignalsHTML(d)}
    <p class="footer-note">${esc(an.note || '')} ${esc(d.gait?.note || '')} ${esc(d.gait?.stability?.note || '')}</p>`;
}

/* ---------- detail: consultation + welfare ---------- */
function missingText(m) {
  if (m === null || m === undefined) return '';
  if (typeof m === 'string') return m;
  if (typeof m === 'object') return m.label || m.message || m.key || JSON.stringify(m);
  return String(m);
}
function welfareCardHTML(card, selectable) {
  const key = String(card.card_key || '');
  const checked = state.welfareSelected.has(key);
  const kindLabel = card.kind === 'institution' ? '제공기관·시설' : '복지서비스';
  const link = card.original_link ? safeUrl(card.original_link) : null;
  const questions = Array.isArray(card.questions) ? card.questions : [];
  const addressLabel = card.address_label ? `<div>${esc(card.address_label)}</div>` : '';
  return `<label class="welfare-card ${checked ? 'selected' : ''}">
    <div class="checkbox-row"><input type="checkbox" data-welfare-card="${esc(key)}" ${checked ? 'checked' : ''} ${selectable ? '' : 'disabled'} /><span>상담 근거로 선택</span></div>
    <div class="row between" style="align-items:flex-start"><h4>${esc(card.title || key)}</h4><span class="pill ${card.is_virtual ? 'amber' : ''}">${esc(kindLabel)}${card.is_virtual ? ' · 가상' : ''}</span></div>
    <p>${esc(card.summary || '')}</p>
    <div class="welfare-meta">
      ${card.support_basis ? `<div><strong>근거·설명:</strong> ${esc(card.support_basis)}</div>` : ''}
      ${card.source_label ? `<div><strong>출처:</strong> ${esc(card.source_label)}${card.collected_at ? ` · 수집 ${esc(card.collected_at)}` : ''}</div>` : ''}
      ${card.eligibility_label ? `<div>${esc(card.eligibility_label)}</div>` : ''}
      ${card.application_label ? `<div>${esc(card.application_label)}</div>` : ''}
      ${card.contact_label ? `<div>${esc(card.contact_label)}</div>` : ''}
      ${card.days ? `<div><strong>운영·이용 일시:</strong> ${esc(card.days)}</div>` : ''}
      ${card.delivery_label ? `<div>${esc(card.delivery_label)}</div>` : ''}
      ${addressLabel}
      ${link ? `<div><a class="link-btn" href="${esc(link)}" target="_blank" rel="noopener noreferrer">${esc(card.original_link_label || '원문 보기')}</a></div>` : (card.original_link_label ? `<div>${esc(card.original_link_label)}</div>` : '')}
    </div>
    ${questions.length ? `<div class="tiny muted"><strong>확인 필요:</strong> ${questions.map(esc).join(' / ')}</div>` : ''}
    ${card.source_note ? `<div class="tiny muted">${esc(card.source_note)}</div>` : ''}
  </label>`;
}
function welfareStepsHTML(steps) {
  if (!Array.isArray(steps) || !steps.length) return '';
  return `<div class="timeline-list">${steps.map((s) => `<div class="timeline-item"><span class="timeline-dot ${s.status === 'ok' ? '' : 'amber'}"></span><div><strong>${esc(s.label || s.key || '조회 단계')}</strong> <span class="pill ${s.status === 'ok' ? '' : 'amber'}" style="margin-left:4px">${esc(s.status || '')}</span><div class="small ink-soft">${esc(s.message || '')}</div><div class="tiny muted">${esc(s.source_label || '')}${s.checked_at ? ` · ${esc(fmtDateTime(s.checked_at))}` : ''}</div></div></div>`).join('')}</div>`;
}
function welfareAttachButtonHTML(c) {
  const lookup = state.welfare?.lookup_id;
  const count = state.welfareSelected.size;
  const hasCase = !!c?.case?.id;
  const can = !!(hasCase && lookup && count > 0);
  return `<button class="btn secondary small" data-action="welfare-attach" data-case="${esc(c?.case?.id || '')}" data-lookup="${esc(lookup || '')}" ${can ? '' : 'disabled'}>선택한 자료를 상담 근거로 연결${count ? ` (${count})` : ''}</button>`;
}
function renderWelfareResultsHTML(c) {
  if (state.welfareError) {
    return `<div class="alert red mt-12">${icon('alert')} <div><strong>복지 조회에 실패했습니다.</strong><br>${esc(state.welfareError)}<br><span class="small">복지 조회가 실패해도 상담 저장과 재연락 등록은 계속할 수 있습니다.</span></div></div>`;
  }
  const w = state.welfare;
  if (!w) {
    return `<div class="empty-state small mt-12"><strong>아직 조회하지 않았습니다.</strong><span>지역과 원하는 지원을 입력해 복지서비스를 찾아보세요. 조회 결과는 상담 저장과 별개입니다.</span></div>`;
  }
  const cards = Array.isArray(w.cards) ? w.cards : [];
  const missing = Array.isArray(w.missing) ? w.missing.map(missingText).filter(Boolean) : [];
  const steps = welfareStepsHTML(w.steps);
  const selectedCount = state.welfareSelected.size;
  return `<div class="alert amber mt-12">${icon('info')} <div><strong>${esc(w.dataset_label || w.dataset || '가상 자료')}</strong><br>${esc(w.notice || '모든 DEMO- 항목은 가상 시험 자료입니다.')}<br><span class="tiny">${esc(w.real_data_note || '')} · 조회 ID ${esc(w.lookup_id || '—')} · 승인 실데이터 ${w.approved_real_data ? '있음' : '없음'} · 외부 호출 ${fmtInt(w.upstream_calls)}회 · 캐시 ${w.cached ? '사용' : '미사용'}</span></div></div>
    <div class="welfare-actions">
      ${welfareAttachButtonHTML(c)}
      <span class="tiny muted">${!c?.case?.id ? '상담 건이 열려야 근거를 연결할 수 있습니다.' : selectedCount ? `${selectedCount}건 선택됨 · 선택한 자료의 스냅샷이 상담 근거로 저장됩니다.` : '연결할 자료를 아래에서 선택해 주세요.'}</span>
    </div>
    ${steps ? `<details class="mt-12"><summary class="small" style="cursor:pointer;font-weight:700">조회 단계 ${Array.isArray(w.steps) ? w.steps.length : 0}개 보기</summary><div class="mt-8">${steps}</div></details>` : ''}
    ${missing.length ? `<div class="alert red mt-12">${icon('alert')} <div><strong>확인 필요·누락 항목</strong><ul style="margin:6px 0 0;padding-left:18px">${missing.map((m) => `<li>${esc(m)}</li>`).join('')}</ul></div></div>` : ''}
    ${cards.length ? `<div class="mt-12">${cards.map((card) => welfareCardHTML(card, true)).join('')}</div>` : `<div class="empty-state small mt-12"><strong>조회된 복지정보가 없습니다.</strong><span>결과가 없어도 상담 내용과 원하는 지원을 저장할 수 있습니다. 지역·키워드를 바꿔 다시 조회해 보세요.</span></div>`}
    <p class="tiny muted mt-12">${esc(w.safety_note || '보행만으로 질환·복지 위기·실제 서비스 이용을 확정하지 않습니다.')}</p>
    <p class="tiny muted mt-8">AI 요약: ${w.ai_summary?.used ? esc(w.ai_summary.text || '') : `사용하지 않음 (외부 호출 ${fmtInt(w.upstream_calls)}회 · 앱 LLM 호출 0회)`}</p>`;
}
function welfareFormHTML(d, c) {
  const pid = d.pid;
  const cons = c?.consultation;
  const region = DRAFT(`welfare_region_${pid}`, '서울 중구');
  const keyword = DRAFT(`welfare_keyword_${pid}`, cons?.desired_support || '식사 지원');
  const scenario = DRAFT(`welfare_scenario_${pid}`, 'normal');
  const dataset = DRAFT(`welfare_dataset_${pid}`, 'auto');
  const scenarioOptions = [['normal', '정상 (가상 서비스·기관)'], ['empty', '결과 없음'], ['missing_detail', '상세 항목 누락'], ['auth_fail', '인증 실패'], ['partial', '부분 결과']];
  const datasetOptions = [['auto', 'auto — 가상 DEMO 자료'], ['real', 'real — 승인 실데이터 없음 확인']];
  return `<form data-form="welfare-search" data-participant="${esc(pid)}" autocomplete="off">
      <div class="field-row mt-12">
        <div class="field"><label for="welfare-region-${esc(pid)}">지역</label><input id="welfare-region-${esc(pid)}" class="input" type="text" data-draft="welfare_region_${esc(pid)}" value="${esc(region)}" placeholder="예: 서울 중구" /></div>
        <div class="field"><label for="welfare-keyword-${esc(pid)}">원하는 지원 · 대상</label><input id="welfare-keyword-${esc(pid)}" class="input" type="text" data-draft="welfare_keyword_${esc(pid)}" value="${esc(keyword)}" placeholder="예: 식사 지원, 급식, 돌봄" /></div>
      </div>
      <div class="field-row mt-12">
        <div class="field"><label for="welfare-scenario-${esc(pid)}">조회 시험 시나리오</label><select id="welfare-scenario-${esc(pid)}" class="select" data-draft="welfare_scenario_${esc(pid)}">${scenarioOptions.map(([v, l]) => `<option value="${v}" ${scenario === v ? 'selected' : ''}>${esc(l)}</option>`).join('')}</select></div>
        <div class="field"><label for="welfare-dataset-${esc(pid)}">자료 구분</label><select id="welfare-dataset-${esc(pid)}" class="select" data-draft="welfare_dataset_${esc(pid)}">${datasetOptions.map(([v, l]) => `<option value="${v}" ${dataset === v ? 'selected' : ''}>${esc(l)}</option>`).join('')}</select></div>
      </div>
      <div class="form-actions"><button class="btn" type="submit">복지서비스 조회</button><span class="tiny muted">현재 승인된 실제 공공데이터·키가 없어 DEMO- 가상 자료만 조회됩니다. 실제 자격·신청·연락처로 오해하지 않도록 가상임을 표시합니다.</span></div>
    </form>`;
}
function welfareSectionHTML(d, c) {
  const pid = d.pid;
  return `<div class="card mt-16" id="welfare-zone">
      <div class="card-title">복지서비스 찾아보기</div>
      <p class="card-sub">원하는 지원과 지역을 입력해 조회합니다. 상담 저장과 복지 조회는 서로 독립적이라, 조회가 실패하거나 결과가 없어도 상담은 저장할 수 있습니다.</p>
      ${welfareFormHTML(d, c)}
      <div id="welfare-results">${renderWelfareResultsHTML(c)}</div>
    </div>`;
}
function evidenceListHTML(c) {
  const ev = c?.welfare_evidence || [];
  return `<div class="card mt-16">
      <div class="card-title">상담에 연결된 복지 근거 <span class="pill">${fmtInt(ev.length)}건</span></div>
      ${ev.length ? `<div class="timeline-list">${ev.map((e) => { const s = e.snapshot || {}; return `<div class="timeline-item"><span class="timeline-dot ${s.is_virtual ? 'amber' : ''}"></span><div><strong>${esc(s.title || e.evidence_key)}</strong> <span class="pill ${s.is_virtual ? 'amber' : 'gray'}">${esc(s.is_virtual ? '가상 근거' : '근거')}</span><div class="tiny muted">${esc(s.source_label || '')} · 키 ${esc(e.evidence_key)} · 연결 ${esc(fmtDateTime(e.created_at))}</div></div></div>`; }).join('')}</div>` : `<p class="card-sub mt-8">아직 연결된 복지 근거가 없습니다. 위에서 복지서비스를 조회하고 선택한 자료를 상담에 연결할 수 있습니다.</p>`}
      <p class="tiny muted mt-8">연결된 근거는 조회 당시 스냅샷으로 저장됩니다. 가상 근거는 실제 자격·신청·연락처가 아닙니다.</p>
    </div>`;
}
function consultationHistoryHTML(c) {
  const cons = c?.consultation;
  const hist = Array.isArray(cons?.history) ? [...cons.history].reverse() : [];
  const transitions = Array.isArray(c?.transitions) ? [...c.transitions].reverse() : [];
  const responses = Array.isArray(c?.guardian_responses) ? [...c.guardian_responses].reverse() : [];
  return `<div class="detail-grid mt-16">
    <div class="card">
      <div class="card-title">상담 저장 이력</div>
      ${hist.length ? `<div class="timeline-list">${hist.map((h) => `<div class="timeline-item"><span class="timeline-dot"></span><div><strong>v${esc(h.version)} · ${esc(h.payload?.service_usage_status || '')}</strong><div class="tiny muted">${esc(fmtDateTime(h.created_at))} · ${esc(h.editor_account_id || '')}</div><div class="small ink-soft">${esc(h.payload?.consultation_text || '')}</div><div class="tiny muted">원하는 지원: ${esc(h.payload?.desired_support || '—')} · 재연락일: ${esc(h.payload?.recontact_date || '—')}</div></div></div>`).join('')}</div>` : `<p class="card-sub mt-8">아직 저장된 상담 이력이 없습니다.</p>`}
    </div>
    <div class="card">
      <div class="card-title">상담 건 진행 이력</div>
      ${transitions.length ? `<div class="timeline-list">${transitions.map((t) => `<div class="timeline-item"><span class="timeline-dot ${t.to_status === 'recontact_planned' ? '' : 'amber'}"></span><div><strong>${esc(t.to_label || t.to_status || '')}</strong><div class="tiny muted">${esc(fmtDateTime(t.created_at))} · ${esc(t.event || '')}${t.actor_account_id ? ` · ${esc(t.actor_account_id)}` : ''}</div></div></div>`).join('')}</div>` : `<p class="card-sub mt-8">진행 이력이 없습니다.</p>`}
      ${responses.length ? `<div class="card-title mt-16" style="font-size:15px">보호자 응답 이력</div><div class="timeline-list">${responses.map((r) => `<div class="timeline-item"><span class="timeline-dot"></span><div><strong>${esc(r.response_label || fallResponseLabel(r.response_type))}</strong><div class="small ink-soft">${esc(r.message || '')}</div><div class="tiny muted">${esc(fmtDateTime(r.created_at))}</div></div></div>`).join('')}</div>` : ''}
    </div>
  </div>`;
}
function consultationFormHTML(c, canSave) {
  const cid = c.case.id;
  const cons = c.consultation;
  const key = (name) => `${name}_${cid}`;
  const text = DRAFT(key('consult_text'), cons?.consultation_text || '');
  const desired = DRAFT(key('consult_desired'), cons?.desired_support || '');
  const usage = DRAFT(key('consult_usage'), cons?.service_usage_status || 'unknown');
  const recontact = DRAFT(key('consult_recontact'), cons?.recontact_date || '');
  const usageOptions = [['unknown', '아직 확인되지 않음'], ['currently_using', '현재 이용 중'], ['not_using', '이용하지 않음']];
  return `<form data-form="consultation-save" data-case="${esc(cid)}" data-participant="${esc(state.detail?.pid || '')}" autocomplete="off">
      <div class="field mt-12"><label for="consult-text-${esc(cid)}">상담 내용 <span class="muted">(필수)</span></label><textarea id="consult-text-${esc(cid)}" class="textarea" data-draft="${esc(key('consult_text'))}" placeholder="보호자 응답 확인 내용, 어르신의 상황, 논의한 지원 등을 기록해 주세요." ${canSave ? '' : 'disabled'}>${esc(text)}</textarea></div>
      <div class="field-row mt-12">
        <div class="field"><label for="consult-desired-${esc(cid)}">원하는 지원</label><input id="consult-desired-${esc(cid)}" class="input" type="text" data-draft="${esc(key('consult_desired'))}" value="${esc(desired)}" placeholder="예: 가정 식사 지원" ${canSave ? '' : 'disabled'} /></div>
        <div class="field"><label for="consult-usage-${esc(cid)}">서비스 이용 여부</label><select id="consult-usage-${esc(cid)}" class="select" data-draft="${esc(key('consult_usage'))}" ${canSave ? '' : 'disabled'}>${usageOptions.map(([v, l]) => `<option value="${v}" ${usage === v ? 'selected' : ''}>${esc(l)}</option>`).join('')}</select></div>
      </div>
      <div class="field-row mt-12">
        <div class="field"><label for="consult-recontact-${esc(cid)}">재연락 예정일</label><input id="consult-recontact-${esc(cid)}" class="input" type="date" data-draft="${esc(key('consult_recontact'))}" value="${esc(recontact)}" ${canSave ? '' : 'disabled'} /></div>
        <div class="field"><label>현재 저장 상태</label><div class="input" style="background:var(--paper);display:flex;align-items:center">${cons ? `저장됨 · v${esc(cons.version)} · ${esc(fmtDateTime(cons.updated_at))}` : '아직 저장되지 않음'}</div></div>
      </div>
      <div class="form-actions">
        <button class="btn" type="submit" ${canSave ? '' : 'disabled'}>${cons ? '상담 수정 저장' : '상담 저장'}</button>
        <span class="tiny muted">상담 저장은 복지 조회·근거 연결과 독립적으로 동작합니다. 입력 중인 내용은 실시간 갱신으로 지워지지 않습니다.</span>
      </div>
    </form>`;
}
function renderDetailConsult() {
  const d = state.detail;
  if (!d) return '';
  if (state.account?.role !== 'social_worker') return '';
  const c = d.caseDetail;
  if (!c) {
    return `<div class="card"><div class="card-title">상담 건이 아직 없습니다</div><p class="card-sub mt-8">현재 이 참여자에게 열린 상담 건이 없습니다. 상담 건이 만들어지면 보호자 응답 확인·상담 저장·복지 연계를 이곳에서 진행할 수 있습니다. 복지서비스 조회는 지금도 사용할 수 있습니다.</p></div>
    ${welfareSectionHTML(d, null)}`;
  }
  const gc = c.case || {};
  const allowed = new Set(c.allowed_actions || []);
  const gr = c.guardian_response;
  const cons = c.consultation;
  const canConfirm = allowed.has('confirm_guardian_response');
  const canSave = allowed.has('save_consultation') || allowed.has('edit_consultation');
  const canPlanRecontact = allowed.has('plan_recontact');
  const caseId = gc.id;
  const pendingHint = gc.status === 'guardian_pending' ? '보호자 응답을 기다리는 중입니다. 응답이 도착하면 복지사가 확인할 수 있습니다.'
    : gc.status === 'guardian_responded' ? '보호자 응답이 도착했습니다. 먼저 “보호자 응답 확인”을 눌러 주세요. 확인 후 상담을 저장할 수 있습니다.'
      : gc.status === 'participation_withdrawn' ? '참여 철회로 상담 건이 종료되었습니다. 추가 저장·연락 계획을 세울 수 없습니다.'
        : '';
  return `<div class="card">
      <div class="row between"><div><div class="card-title">상담 건 ${esc(caseId)}</div><div class="card-sub">${esc(gc.cause_label || '')} · 발생일 ${esc(gc.trigger_date || '—')} · ${esc(gc.status_label || '')}</div></div><span class="pill ${gc.status === 'guardian_pending' ? 'amber' : gc.status === 'guardian_responded' ? 'blue' : gc.status === 'participation_withdrawn' ? 'red' : 'green'}">${esc(gc.status_label || '')}</span></div>
      <div class="case-progress">${caseChips(gc.status, true)}</div>
      ${gc.review_required ? `<div class="alert red mt-12">${icon('alert')} <div><strong>검토가 필요합니다.</strong><br>${esc(gc.review_reason || '')}</div></div>` : ''}
      <div class="mt-12">
        <div class="card-title" style="font-size:15px">보호자 응답</div>
        ${gr ? `<div class="alert blue mt-8">${icon('message')} <div><strong>${esc(gr.response_label || fallResponseLabel(gr.response_type))}</strong><div class="small">${esc(gr.message || '메시지 없음')}</div><div class="tiny">${esc(fmtDateTime(gr.created_at))} · ${esc(gr.guardian_account_id || '')}</div></div></div>` : `<div class="alert amber mt-8">${icon('clock')} <div>아직 보호자 응답이 없습니다. 보호자 응답이 도착하면 이곳에 표시됩니다.</div></div>`}
        ${canConfirm ? `<div class="form-actions"><button class="btn amber" data-action="case-confirm" data-case="${esc(caseId)}">${icon('check')} 보호자 응답 확인</button><span class="tiny muted">확인하면 상담 저장 단계로 넘어갑니다.</span></div>` : ''}
        ${pendingHint ? `<p class="tiny muted mt-8">${esc(pendingHint)}</p>` : ''}
      </div>
    </div>
    <div class="card mt-16">
      <div class="card-title">상담 내용 저장</div>
      <p class="card-sub">상담 내용과 원하는 지원, 서비스 이용 여부, 재연락 예정일을 기록합니다. 상담 원문은 복지사 화면에만 표시됩니다.</p>
      ${consultationFormHTML(c, canSave)}
      <div class="welfare-actions">
        <button class="btn secondary small" data-action="plan-recontact" data-case="${esc(caseId)}" data-participant="${esc(d.pid)}" ${canPlanRecontact ? '' : 'disabled'}>${gc.recontact_planned_at ? '재연락 예정일 다시 등록' : '재연락 예정 등록'}</button>
        ${gc.recontact_planned_at ? `<span class="pill">재연락 예정 · ${esc(fmtDate(cons?.recontact_date || gc.recontact_planned_at))}</span>` : `<span class="tiny muted">${cons?.recontact_date ? `상담에 저장된 재연락일 ${esc(fmtDate(cons.recontact_date))} · 아직 재연락 예정으로 등록되지 않았습니다.` : '상담 저장 후 재연락 예정을 등록할 수 있습니다.'}</span>`}
      </div>
      <p class="tiny muted mt-8">“재연락 예정 등록”은 상담에 입력한 재연락 예정일(저장된 상담이 있으면 해당 날짜)을 사용합니다. 복지 조회나 근거 연결이 실패해도 상담 저장과 재연락 등록은 별도로 진행됩니다.</p>
    </div>
    ${welfareSectionHTML(d, c)}
    ${evidenceListHTML(c)}
    ${consultationHistoryHTML(c)}`;
}
function renderDetailTab() {
  const tab = state.detail?.tab || 'overview';
  if (tab === 'analysis') return renderDetailAnalysis();
  if (tab === 'consult' && state.account?.role === 'social_worker') return renderDetailConsult();
  return renderDetailOverview();
}
function renderDetailChrome() {
  const d = state.detail;
  const role = state.account?.role;
  const pid = d.pid;
  const tabs = [['overview', '요약'], ['analysis', '활동·보행 분석']];
  if (role === 'social_worker') tabs.push(['consult', '상담·복지 연계']);
  const backHref = role === 'social_worker' ? '#/dashboard' : role === 'elder' ? '#/elder' : '#/guardian';
  const backLabel = role === 'social_worker' ? '대시보드' : role === 'elder' ? '오늘의 안부' : '보호자 화면';
  const active = navForRole(role);
  app.innerHTML = appShell(`<section class="page ${role === 'social_worker' ? '' : 'narrow'}">
    <div class="breadcrumb"><a href="${backHref}">${esc(backLabel)}</a>${icon('chevron_right')}<span>${esc(d.name || `참여자 ${pid}`)}</span></div>
    <div class="page-head">
      <div><h1>${esc(d.name || `참여자 ${pid}`)}</h1><p class="sub">${d.demo?.label ? esc(d.demo.label) + ' · ' : ''}개인 기준선에서 출발해 오늘의 변화와 지난 흐름을 함께 봅니다.</p></div>
      <div class="row"><span class="pill amber">가상 시연 자료</span>${role === 'social_worker' ? `<a class="btn secondary small" href="#/live/${encodeURIComponent(pid)}">${icon('slipper')} 실시간 슬리퍼 보기</a>` : ''}</div>
    </div>
    ${role === 'social_worker' ? '<div id="detail-fall-zone"></div>' : ''}
    <div class="detail-tabs" role="tablist" aria-label="참여자 상세 탭">
      ${tabs.map(([key, label]) => `<button class="tab-btn ${d.tab === key ? 'active' : ''}" role="tab" aria-selected="${d.tab === key}" data-action="detail-tab" data-tab="${key}">${esc(label)}</button>`).join('')}
    </div>
    <div id="detail-tab-content">${renderDetailTab()}</div>
    <p class="footer-note">${esc(d.baseline?.note || '')} · 모든 판정은 개인 기준선과 규칙·통계에 기반하며 의료 진단이 아닙니다. 복지정보는 현재 가상 DEMO 자료만 제공됩니다.</p>
  </section>`, active);
  updateDetailFallZone(state.realtimePayload);
}
function refreshDetailView() {
  if (state.page?.name !== 'detail') return;
  const d = state.detail;
  if (!d) return;
  document.querySelectorAll('.detail-tabs .tab-btn').forEach((btn) => {
    const on = btn.dataset.tab === d.tab;
    btn.classList.toggle('active', on);
    btn.setAttribute('aria-selected', on ? 'true' : 'false');
  });
  setHTMLById('detail-tab-content', renderDetailTab());
  updateDetailFallZone(state.realtimePayload);
}
function updateDetailFallZone(payload) {
  if (state.page?.name !== 'detail' || state.account?.role !== 'social_worker') return;
  const d = state.detail;
  if (!d) return;
  const p = payload && payload.role === 'social_worker' ? (payload.participants || []).find((x) => x.participant_id === d.pid) : null;
  updateFallZone(document.getElementById('detail-fall-zone'), p?.fall_event || null, { role: 'social_worker', name: d.name, participantId: d.pid });
}
function switchDetailTab(tab) {
  const d = state.detail;
  if (!d) return;
  const allowed = ['overview', 'analysis'];
  if (state.account?.role === 'social_worker') allowed.push('consult');
  d.tab = allowed.includes(tab) ? tab : 'overview';
  const hash = `#/participants/${encodeURIComponent(d.pid)}${d.tab === 'overview' ? '' : `/${d.tab}`}`;
  if (window.location.hash !== hash) history.replaceState(null, '', hash);
  refreshDetailView();
}

async function loadDetailPage(route, token) {
  const pid = route.params.id;
  const role = state.account?.role;
  let tab = route.params.tab || 'overview';
  const tabs = ['overview', 'analysis'].concat(role === 'social_worker' ? ['consult'] : []);
  if (!tabs.includes(tab)) tab = 'overview';
  state.page = { name: 'detail', pid, intervals: [], onRealtime: (payload) => updateDetailFallZone(payload) };
  state.welfare = null;
  state.welfareError = null;
  state.welfareSelected = new Set();
  state.welfarePid = null;
  app.innerHTML = appShell(loadingBlock('개인 기록을 불러오는 중입니다…'), navForRole(role));
  try {
    let entry = null;
    let dash = null;
    let ov = null;
    let gs = null;
    let participantInfo = null;
    let name = `참여자 ${pid}`;
    if (role === 'social_worker') {
      dash = await api('/api/dashboard');
      if (token !== state.routeSeq) return;
      entry = (dash.participants || []).find((p) => p.participant?.id === pid);
      if (!entry) {
        const err = { status: 403, message: '담당하고 있는 참여자만 볼 수 있습니다.' };
        throw err;
      }
      participantInfo = entry.participant;
      name = participantInfo?.display_name || name;
    } else if (role === 'elder') {
      ov = await api('/api/elder/overview');
      if (token !== state.routeSeq) return;
      participantInfo = ov.participant || {};
      name = participantInfo.display_name || name;
      if (pid !== (ov.account?.participant_id || participantInfo.id)) {
        throw { status: 403, message: '본인의 기록만 볼 수 있습니다.' };
      }
    } else if (role === 'guardian') {
      gs = await api('/api/guardian/summary');
      if (token !== state.routeSeq) return;
      participantInfo = gs.participant || {};
      name = participantInfo.display_name || name;
      if (pid !== participantInfo.id) {
        throw { status: 403, message: '공유 동의된 어르신의 기록만 볼 수 있습니다.' };
      }
    }
    const [baseline, daily, trends, gait, anomalies] = await Promise.all([
      api(`/api/participants/${encodeURIComponent(pid)}/baseline`),
      api(`/api/participants/${encodeURIComponent(pid)}/daily`),
      api(`/api/participants/${encodeURIComponent(pid)}/trends`),
      api(`/api/participants/${encodeURIComponent(pid)}/gait-stability`),
      api(`/api/participants/${encodeURIComponent(pid)}/anomalies`),
    ]);
    if (token !== state.routeSeq) return;
    let caseDetail = null;
    if (role === 'social_worker' && entry?.case?.id) {
      try { caseDetail = await api(`/api/cases/${encodeURIComponent(entry.case.id)}`); }
      catch (e) { if (e.status !== 403 && e.status !== 404) throw e; }
    }
    if (token !== state.routeSeq) return;
    state.detail = { pid, tab, name, participantInfo, dashboard: dash, entry, baseline, daily, trends, gait, anomalies, caseDetail, demo: baseline?.series?.virtual_demo ? { label: '가상 시연 데이터' } : null };
    state.page = { name: 'detail', pid, intervals: [], onRealtime: (payload) => updateDetailFallZone(payload) };
    renderDetailChrome();
    startPolling();
  } catch (err) {
    if (token !== state.routeSeq || err.status === 401) return;
    const status = err.status || 0;
    const title = status === 403 ? '이 기록을 볼 수 없습니다' : status === 404 ? '참여자 기록을 찾을 수 없습니다' : '개인 기록을 불러오지 못했습니다';
    renderErrorPage(title, err.message || '잠시 후 다시 시도해 주세요.', { retry: status !== 403 && status !== 404 });
  }
}

async function reloadDetailAfterAction() {
  const d = state.detail;
  if (!d || state.account?.role !== 'social_worker') return;
  const dash = await api('/api/dashboard');
  state.dashboard = dash;
  const entry = (dash.participants || []).find((p) => p.participant?.id === d.pid) || null;
  let caseDetail = null;
  if (entry?.case?.id) {
    try { caseDetail = await api(`/api/cases/${encodeURIComponent(entry.case.id)}`); }
    catch (e) { if (e.status !== 403 && e.status !== 404) throw e; }
  }
  d.dashboard = dash;
  d.entry = entry;
  d.caseDetail = caseDetail;
  if (entry?.participant) { d.participantInfo = entry.participant; d.name = entry.participant.display_name || d.name; }
  refreshDetailView();
}

/* ---------- live smart slipper (social worker) ---------- */
function participantName(pid) {
  const p = (state.dashboard?.participants || []).find((x) => x.participant?.id === pid);
  return p?.participant?.display_name || `가상 참여자 ${pid}`;
}
function sourcePillHTML(rt) {
  if (!rt) return '';
  const cls = rt.source === 'simul_public_replay' ? 'blue' : rt.source === 'arduino_realtime' ? 'green' : 'gray';
  return `<span class="pill ${cls}">${esc(rt.source_label || rt.source || '출처')}</span>`;
}
const LIVE_EMPTY_MSG = '실시간 세션이 없습니다. 재생 패널에서 SIMUL 공개 데이터를 시작하거나, 아두이노·시뮬레이터 패킷을 기다려 주세요.';
function renderLiveSummary(rt) {
  const cards = [
    ['현재 상태', rt ? esc(rt.display?.label || '확인 중') : '세션 없음', rt ? `${esc(rt.display?.model_label || '')}${rt.display?.hold_reason ? ` · 보류: ${esc(holdReasonLabel(rt.display.hold_reason))}` : ''}` : '측정 준비 중'],
    ['슬리퍼 연결', rt ? esc(rt.connection_label || '—') : '—', rt ? `${rt.measurement_active ? '측정 중' : '측정 중 아님'} · ${esc(rt.wear_label || '착용 상태 없음')}` : '수신 대기'],
    ['세션 걸음 수', rt && rt.steps && isNum(rt.steps.total) ? fmtInt(rt.steps.total) : '—', rt ? (rt.pressure_available && rt.steps && isNum(rt.steps.total) ? `왼발 ${fmtInt(rt.steps.left)} · 오른발 ${fmtInt(rt.steps.right)}` : '압력·걸음 규칙 미제공') : '세션 없음'],
    ['마지막 패킷', rt ? (rt.last_packet_at ? esc(fmtTime(rt.last_packet_at)) : '—') : '—', rt ? `${esc(rt.quality_label || '')} · 패킷 ${fmtInt(rt.packet_count)}` : '1초마다 확인'],
  ];
  return `<div class="live-summary">${cards.map(([k, v, s]) => `<div class="live-kpi"><div class="k">${esc(k)}</div><div class="v">${v}</div><div class="s">${s}</div></div>`).join('')}</div>`;
}
function renderLiveCurrent(rt) {
  if (!rt) return `<div class="card-title">현재 상태와 모델 판정</div><div class="empty-state"><strong>아직 실시간 데이터가 없습니다.</strong><span>${esc(LIVE_EMPTY_MSG)}</span></div>`;
  const pending = rt.pending_inference;
  const prev = rt.previous_prediction;
  const alerts = Array.isArray(rt.alerts) ? rt.alerts : [];
  return `<div class="row between"><div class="card-title">현재 상태와 모델 판정</div>${sourcePillHTML(rt)}</div>
    <div class="metric-v big mt-8" style="font-size:28px">${esc(rt.display?.label || '—')}</div>
    <div class="metric-sub">활동 상태: ${esc(rt.activity_label || '—')} · 품질: ${esc(rt.quality_label || '—')}${rt.display?.hold_reason ? ` · 보류 사유: ${esc(holdReasonLabel(rt.display.hold_reason))}` : ''}</div>
    <div class="status-stack mt-8">
      ${rt.calibration?.label ? `<span class="pill gray">${esc(rt.calibration.label)}</span>` : ''}
      ${rt.replay ? `<span class="pill blue">${icon('activity')} 공개 재생 중 · ${esc(rt.replay.file || '')}</span>` : ''}
      ${rt.active_model_label ? `<span class="pill outline">활성 모델 ${esc(rt.active_model_label)}</span>` : ''}
    </div>
    ${pending ? `<div class="alert blue mt-12">${icon('clock')} <div><strong>양발 패킷 대기 중 — 새 판정을 보류합니다.</strong><br><span class="small">${esc(pending.waiting_for === 'right' ? '오른발' : pending.waiting_for === 'left' ? '왼발' : '반대발')} 패킷을 기다리고 있습니다. 도착한 쪽: ${esc(pending.arrived_side || '—')} · 남은 대기 ${isNum(pending.remaining_wait_ms) ? `${Math.max(0, Math.ceil(Number(pending.remaining_wait_ms)))}ms` : '—'}${pending.timed_out ? ' · 대기 시간 초과' : ''}. 이전 예측을 새 예측처럼 사용하지 않습니다.</span></div></div>` : ''}
    ${prev && pending ? `<div class="alert blue mt-8">${icon('info')} <div><strong>직전 정상 예측(별도 보존): ${esc(prev.label_ko || prev.label || '—')}</strong><br><span class="small">${esc(prev.model_label || prev.model || '')} · ${prev.last_inference_at ? esc(fmtTime(prev.last_inference_at)) : '—'} · 현재 판정과 분리된 값입니다.</span></div></div>` : ''}
    ${alerts.length ? `<div class="alert amber mt-12">${icon('alert')} <div>${alerts.map((a) => `<div><strong>${esc(a.label || a.code || '알림')}</strong>${a.severity ? ` · ${esc(a.severity)}` : ''}</div>`).join('')}</div></div>` : ''}
    ${rt.connection_status && rt.connection_status !== 'connected' ? `<div class="alert red mt-12">${icon('wifi_off')} <div><strong>${esc(rt.connection_label || '연결 상태 이상')}</strong><br><span class="small">연결이 끊기거나 지연되면 서버는 이전 예측을 지우고 현재 상태를 다시 판정합니다. 표시된 라벨을 그대로 확인해 주세요.</span></div></div>` : ''}
    <p class="tiny muted mt-8">${esc(rt.source_note || '')}${rt.display?.model_version ? ` · ${esc(rt.display.model_version)}` : ''}</p>`;
}
function renderLiveModels(rt) {
  if (!rt) return `<div class="card-title">모델 비교</div><div class="empty-state small">${esc(LIVE_EMPTY_MSG)}</div>`;
  const models = rt.ml_models || {};
  const order = ['lr', 'xgb', 'cnn1d', 'cnn_lstm'];
  const keys = order.filter((k) => models[k]).concat(Object.keys(models).filter((k) => !order.includes(k)));
  const rows = keys.map((key) => {
    const m = models[key] || {};
    const active = key === rt.active_model;
    const predicted = m.prediction_status === 'predicted';
    const statusText = predicted ? (m.label_ko || m.label || '예측') : m.prediction_status === 'hold' ? `보류${m.hold_reason ? ` · ${holdReasonLabel(m.hold_reason)}` : ''}` : '실행 안 됨';
    const tone = predicted ? '' : m.prediction_status === 'hold' ? 'amber' : 'gray';
    const prob = m.probabilities || {};
    const cell = (v) => isNum(v) ? `<div class="mono">${(Number(v) * 100).toFixed(1)}%</div>${probBar(v)}` : '<span class="muted">—</span>';
    return `<tr class="${active ? 'active' : ''}">
      <td><div class="model-name">${esc(m.model_label || key)} ${active ? '<span class="pill" style="font-size:10px;padding:2px 7px">활성</span>' : ''}</div><div class="model-version">${esc(key)} · ${esc(m.model_version || '버전 없음')} · ${esc(m.status || '상태 없음')}</div></td>
      <td><span class="pill ${tone}">${esc(statusText)}</span>${m.note ? `<div class="model-version">${esc(m.note)}</div>` : ''}</td>
      <td>${cell(prob.walking)}</td>
      <td>${cell(prob.standing)}</td>
      <td class="mono">${isNum(m.inference_ms) ? `${Number(m.inference_ms).toFixed(2)} ms` : '—'}</td>
    </tr>`;
  }).join('');
  const ma = rt.model_agreement || {};
  const predicted = Object.entries(ma.predicted_labels || {});
  const agreeText = predicted.length
    ? (ma.all_agree ? `모든 모델이 같은 라벨(${esc(predicted[0][1])})로 판단했습니다.` : `모델 간 의견이 다릅니다. 불일치: ${esc((ma.disagreeing_models || []).join(', ') || '—')}`)
    : '표시할 모델 판정이 없습니다.';
  const mr = rt.model_rule || {};
  let ruleText = '';
  if (mr.comparison === 'available') {
    ruleText = mr.conflict ? '모델 판정과 압력 기반 규칙이 서로 다릅니다.' : mr.agreement ? '모델 판정과 압력 기반 규칙이 일치합니다.' : `규칙 상태: ${mr.rule_state || '—'}`;
  } else {
    ruleText = `규칙 비교 불가 (${mr.reason === 'rule_unavailable' ? '압력 규칙을 신뢰할 수 없음' : mr.reason || '사유 없음'}) — 모델 불일치로 계산하지 않습니다.`;
  }
  return `<div class="row between"><div class="card-title">모델 비교</div><span class="pill gray">활성 ${esc(rt.active_model_label || rt.active_model || '—')}</span></div>
    <p class="card-sub">같은 IMU 창에 대해 서로 다른 모델과 압력 규칙이 어떻게 판단했는지 비교합니다. 보류된 모델은 확률을 표시하지 않습니다.</p>
    <div style="overflow-x:auto"><table class="model-table"><thead><tr><th>모델</th><th>판정</th><th>걷기 확률</th><th>서기 확률</th><th>추론 시간</th></tr></thead><tbody>${rows || '<tr><td colspan="5" class="muted">모델 결과가 없습니다.</td></tr>'}</tbody></table></div>
    <div class="alert ${ma.disagreement ? 'amber' : 'blue'} mt-12">${icon('chart')} <div><strong>모델 합의:</strong> ${agreeText}<br><strong>규칙 비교:</strong> ${esc(ruleText)}</div></div>`;
}
function imuSeriesChart(rt, attr, unit, colorL, colorR) {
  const imu = rt.imu_series || {};
  const left = Array.isArray(imu.left) ? imu.left : [];
  const right = Array.isArray(imu.right) ? imu.right : [];
  if (!left.length && !right.length) return `<div class="empty-state small">IMU 샘플이 아직 없습니다.</div>`;
  const labels = (left.length ? left : right).map((s) => `${Math.round(Number(s.rel_ms) || 0)}ms`);
  const mag = (s) => {
    const v = attr === 'accel' ? [s.ax, s.ay, s.az] : [s.gx, s.gy, s.gz];
    if (!v.every((x) => isNum(x))) return null;
    const [x, y, z] = v.map(Number);
    return Math.sqrt(x * x + y * y + z * z);
  };
  const series = [
    { name: '왼발', color: colorL, points: left.map((s) => ({ x: `${Math.round(Number(s.rel_ms) || 0)}ms`, y: mag(s) })) },
    { name: '오른발', color: colorR, points: right.map((s) => ({ x: `${Math.round(Number(s.rel_ms) || 0)}ms`, y: mag(s) })) },
  ];
  return lineChart(series, { labels, width: 640, height: 190, maxXLabels: 6, showLegend: true, title: attr === 'accel' ? 'IMU 가속도 크기' : 'IMU 각속도 크기' });
}
function renderLiveImu(rt) {
  if (!rt) return `<div class="card-title">IMU 시계열</div><div class="empty-state small">${esc(LIVE_EMPTY_MSG)}</div>`;
  return `<div class="row between"><div class="card-title">IMU 시계열 · 최근 60샘플</div><span class="pill gray">${esc(rt.source === 'simul_public_replay' ? 'SIMUL 공개 IMU' : rt.source === 'arduino_realtime' ? '아두이노 실측 IMU' : '합성 IMU')}</span></div>
    <p class="card-sub">각 시점의 가속도(ax·ay·az)와 각속도(gx·gy·gz)의 벡터 크기입니다. 좌우 슬리퍼를 서로 다른 색으로 표시합니다.</p>
    <div class="chart-stack mt-12">
      <div><div class="chart-card-title"><h3>가속도 크기</h3><span>단위: ${esc(rt.imu_series?.units?.accel || 'm/s²')}</span></div>${imuSeriesChart(rt, 'accel', rt.imu_series?.units?.accel || 'm/s²', '#1d5b47', '#b56e2c')}</div>
      <div><div class="chart-card-title"><h3>각속도 크기</h3><span>단위: ${esc(rt.imu_series?.units?.gyro || 'rad/s')}</span></div>${imuSeriesChart(rt, 'gyro', rt.imu_series?.units?.gyro || 'rad/s', '#365f7c', '#b34a3f')}</div>
    </div>
    <p class="tiny muted mt-8">표본 수: 왼발 ${fmtInt((rt.imu_series?.left || []).length)}개 · 오른발 ${fmtInt((rt.imu_series?.right || []).length)}개 · 샘플레이트 ${fmtNum(rt.imu_series?.units?.sample_rate_hz, 0)}Hz${rt.imu_series?.units?.accel_includes_gravity ? ' · 가속도에 중력 포함' : ''}</p>`;
}
function renderLivePressureChart(rt) {
  if (!rt) return `<div class="card-title">압력 추이</div><div class="empty-state small">${esc(LIVE_EMPTY_MSG)}</div>`;
  const left = rt.pressure?.left?.series || [];
  const right = rt.pressure?.right?.series || [];
  if (!rt.pressure_available || (!left.length && !right.length)) {
    const why = rt.source === 'simul_public_replay' ? 'SIMUL 공개 데이터는 IMU 전용이라 압력 값이 없습니다(미측정).' : '아직 압력 샘플이 수신되지 않았습니다.';
    return `<div class="card-title">압력 추이 · 최근 60샘플</div><div class="empty-state small"><strong>압력 미측정</strong><span>${esc(why)}</span></div>`;
  }
  const labels = (left.length ? left : right).map((s) => `${Math.round(Number(s.rel_ms) || 0)}ms`);
  const mk = (name, color, arr, field, dashed = false) => ({ name, color, points: arr.map((s) => ({ x: `${Math.round(Number(s.rel_ms) || 0)}ms`, y: isNum(s[field]) ? Number(s[field]) : null })), dashed });
  const series = [
    mk('왼발 뒤꿈치', '#1d5b47', left, 'heel'),
    mk('왼발 발볼', '#2d7a61', left, 'ball', true),
    mk('오른발 뒤꿈치', '#b56e2c', right, 'heel'),
    mk('오른발 발볼', '#365f7c', right, 'ball', true),
  ];
  return `<div class="row between"><div class="card-title">압력 추이 · 최근 60샘플</div><span class="pill gray">보정 상대값 0~1</span></div>
    <p class="card-sub">왼발·오른발 각각 뒤꿈치와 발볼, 두 지점의 값만 표시합니다. kgf 환산값이나 발바닥 전체 분포가 아닙니다.</p>
    <div class="mt-12">${lineChart(series, { labels, width: 640, height: 220, yMin: 0, yMax: 1, maxXLabels: 6, showLegend: true, title: '압력 추이' })}</div>`;
}
function recoveryLabel(s) { return { not_required: '필요 없음', recovering: '복구 확인 중', recovered: '복구됨', unavailable: '해당 없음' }[s] || s || '—'; }
function saturationLabel(s) { return { normal: '정상', brief_saturation: '짧은 포화', saturation_suspected: '포화 의심', recovered: '복구됨', direction_unknown: '방향 미확정', normalized_input: '정규화 입력', unconfirmed: '미확인', unavailable: '해당 없음' }[s] || s || '—'; }
function pressureSensorCardHTML(sensor, title, ps) {
  const mode = ps?.mode || 'unavailable';
  const adc = mode === 'adc' || mode === 'mixed';
  const quality = sensor?.saturation_quality || (adc ? 'unconfirmed' : mode === 'normalized' ? 'normalized_input' : 'unavailable');
  const tone = quality === 'saturation_suspected' ? 'amber' : quality === 'recovered' || quality === 'normal' ? 'green' : 'gray';
  const intensity = isNum(sensor?.relative_contact_intensity) ? Number(sensor.relative_contact_intensity).toFixed(2) : '—';
  const meta = adc
    ? `ADC 원시값 ${fmtInt(sensor?.raw_adc)} · 현재 포화 ${isNum(sensor?.current_saturation_duration_ms) ? `${Math.round(Number(sensor.current_saturation_duration_ms))}ms` : '—'} · 최근 포화 ${isNum(sensor?.recent_saturation_ratio) ? `${(Number(sensor.recent_saturation_ratio) * 100).toFixed(1)}%` : '—'} · 복구 ${esc(recoveryLabel(sensor?.recovery_state))}`
    : `정규화 입력 · ADC 포화 판정 해당 없음 · 접촉 시점 ${sensor?.contact_timing_reliable === false ? '불신뢰' : '신뢰'}`;
  return `<div class="pressure-sensor-card">
    <div class="row between"><h4>${esc(title)}</h4><span class="pill ${tone}">${esc(saturationLabel(quality))}</span></div>
    <div class="metric-v mt-8">${intensity}</div>
    <div class="ps-meta">상대 접촉 강도 (0~1, kgf 아님)<br>${meta}${adc ? `<br>세션 누적 포화 ${fmtInt(sensor?.cumulative_saturation_count)}회 · 최대 연속 ${isNum(sensor?.max_saturation_duration_ms) ? `${Math.round(Number(sensor.max_saturation_duration_ms))}ms` : '—'} · ${sensor?.contact_timing_reliable === false ? '접촉 시점 불신뢰' : '접촉 시점 신뢰'}` : ''}</div>
  </div>`;
}
function renderLiveSlipper(rt) {
  if (!rt) return `<div class="card-title">스마트 슬리퍼 · 뒤꿈치와 발볼</div><div class="empty-state small">${esc(LIVE_EMPTY_MSG)}</div>`;
  const ps = rt.pressure_sensors || {};
  const avail = !!rt.pressure_available;
  const mode = ps.mode || 'unavailable';
  const reliability = ps.overall_reliability || 'not_applicable';
  const reliabilityLabel = { reliable: '센서 상태 신뢰', partial_saturation_uncertain: '일부 포화로 접촉 시점 불확실', not_applicable: 'ADC 포화 판정 해당 없음' }[reliability] || reliability;
  let sensorsHTML = '';
  if (avail) {
    const s = ps.sensors || {};
    sensorsHTML = `<div class="pressure-sensors">
      ${pressureSensorCardHTML(s.left?.heel, '왼발 뒤꿈치', ps)}
      ${pressureSensorCardHTML(s.left?.ball, '왼발 발볼', ps)}
      ${pressureSensorCardHTML(s.right?.heel, '오른발 뒤꿈치', ps)}
      ${pressureSensorCardHTML(s.right?.ball, '오른발 발볼', ps)}
    </div>`;
  } else {
    sensorsHTML = `<div class="alert blue mt-12">${icon('info')} <div><strong>압력 값이 없습니다(미측정).</strong><br>${esc(rt.source === 'simul_public_replay' ? 'SIMUL 공개 재생은 IMU 전용이라 압력·걸음·접촉 규칙을 제공하지 않습니다.' : '압력 샘플이 수신되면 네 지점의 상대 강도와 포화 상태가 표시됩니다.')}</div></div>`;
  }
  return `<div class="row between"><div class="card-title">스마트 슬리퍼 · 뒤꿈치와 발볼</div><span class="pill ${reliability === 'partial_saturation_uncertain' ? 'amber' : 'gray'}">${esc(reliabilityLabel)}</span></div>
    <p class="card-sub">실제로 부착된 네 지점(좌·우 × 뒤꿈치·발볼)만 표시합니다. 발바닥 전체 압력 분포는 측정하지 않아 그리지 않습니다.</p>
    ${pressureFootSvg(rt.pressure?.left, rt.pressure?.right, { pressureAvailable: avail })}
    ${sensorsHTML}
    <p class="tiny muted mt-8">압력 모드: ${esc(mode)} · ${esc(ps.note || '')}</p>`;
}
function renderLiveQuality(rt) {
  if (!rt) return `<div class="card-title">세션·처리 품질</div><div class="empty-state small">${esc(LIVE_EMPTY_MSG)}</div>`;
  const cal = rt.calibration || {};
  const w = rt.ml_window || {};
  const proc = rt.processing || {};
  const ps = rt.pressure_sensors || {};
  const cfg = ps.config || ps.demo_thresholds || {};
  const reasons = Array.isArray(rt.reasons) ? rt.reasons : [];
  const row = (k, v) => `<div class="kv-row"><span>${esc(k)}</span><span>${esc(v)}</span></div>`;
  return `<div class="card-title">세션·처리 품질</div>
    <div class="kv-list">
      ${row('세션 ID', rt.session_id || '—')}
      ${row('연결 상태', `${rt.connection_label || '—'} (${rt.connection_status || '—'})`)}
      ${row('측정 상태', `${rt.measurement_active ? '측정 중' : '측정 중 아님'}${rt.closed ? ' · 세션 종료' : ''}`)}
      ${row('패킷', `${fmtInt(rt.packet_count)} 수락 · 중복 ${fmtInt(rt.duplicate_count)} · 충돌 ${fmtInt(rt.conflict_count)}`)}
      ${row('유효 / 불충분 창', `${fmtInt(rt.valid_seconds)}초 / ${fmtInt(rt.insufficient_seconds)}초 · 전체 ${fmtInt(rt.window_count)}창`)}
      ${row('보정', `${cal.label || cal.status || '—'}`)}
      ${row('모델 입력 창', `유효=${w.valid ? '예' : '아니오'} · 왼발 ${fmtInt(w.sample_count_left)}/${fmtInt(w.expected_samples)} · 오른발 ${fmtInt(w.sample_count_right)}/${fmtInt(w.expected_samples)}`)}
      ${w.reason ? row('입력 창 보류 사유', `${w.reason}${w.reason_detail ? ` — ${w.reason_detail}` : ''}`) : ''}
      ${row('활성 모델', rt.active_model_label || rt.active_model || '—')}
      ${row('마지막 추론', rt.last_inference_at ? `${fmtTime(rt.last_inference_at)} (${fmtDateTime(rt.last_inference_at)})` : '—')}
    </div>
    ${reasons.length ? `<div class="alert blue mt-12">${icon('info')} <div><strong>서버 참고 사유</strong><br>${reasons.map(esc).join(' · ')}</div></div>` : ''}
    ${cal.note ? `<p class="tiny muted mt-8">${esc(cal.note)}</p>` : ''}
    <details class="mt-8"><summary class="small" style="cursor:pointer;font-weight:700">처리 감사 · 포화 설정 보기</summary>
      <div class="kv-list mt-8">
        ${row('단위 변환 패킷', `${fmtInt(proc.unit_conversion_applied_packets)} (LSB→물리 ${fmtInt(proc.register_lsb_conversion_packets)} · 보정 ${fmtInt(proc.imu_calibration_applied_packets)})`)}
        ${row('ADC 변환 / 누락 보정', `${fmtInt(proc.pressure_adc_conversion_applied_packets)} / ${fmtInt(proc.pressure_adc_missing_calibration_packets)} 패킷`)}
        ${row('실측 보정 허용', proc.actual_calibration_allowed ? '예 (아두이노 실측)' : '아니오 (시뮬레이터·재생)')}
        ${row('포화 의심 기준', `${fmtInt(cfg.saturation_long_ms)}ms 초과 또는 최근 창 비율 ${isNum(cfg.saturation_ratio_watch) ? `${(Number(cfg.saturation_ratio_watch) * 100).toFixed(0)}%` : '—'} 이상`)}
        ${row('복구 기준', `정상 ${fmtInt(cfg.recovery_normal_ms)}ms 연속 + 접촉 해제(≤ ${fmtNum(cfg.recovery_release_intensity, 2)}) · 기준 근거 ${cfg.basis || '—'}`)}
        ${row('발별 접촉 시점 신뢰', `왼발 ${ps.foot_timing_reliable?.left === false ? '불신뢰' : ps.foot_timing_reliable?.left === true ? '신뢰' : '—'} · 오른발 ${ps.foot_timing_reliable?.right === false ? '불신뢰' : ps.foot_timing_reliable?.right === true ? '신뢰' : '—'}`)}
      </div>
      <p class="tiny muted mt-8">${esc(cfg.note || ps.note || '')}</p>
    </details>`;
}
function gaitLiveValue(unit, v) { return isNum(v) ? fmtGaitValue(unit, v) : '—'; }
function renderLiveGait(rt) {
  if (!rt) return `<div class="card-title">보행 특징</div><div class="empty-state small">${esc(LIVE_EMPTY_MSG)}</div>`;
  const gf = rt.gait_features;
  if (!rt.pressure_available || !gf || gf.pressure_available === false) {
    return `<div class="card-title">보행 특징</div><div class="empty-state small"><strong>보행 특징 미측정</strong><span>${esc(rt.source === 'simul_public_replay' ? '공개 재생은 압력이 없어 접지 시간·걸음 간격·뒤꿈치→발볼 시간을 계산하지 않습니다.' : '압력 규칙을 사용할 수 없어 보행 특징을 계산하지 않습니다.')}</span></div>`;
  }
  const ct = gf.contact_time_ms || {};
  const si = gf.step_interval_ms || {};
  const alt = gf.alternating_step_interval_ms || {};
  const hb = gf.heel_to_ball_ms || {};
  const items = [
    ['왼발 접지 시간', gaitLiveValue('ms', ct.left?.mean_ms), ct.left ? `걸음 ${fmtInt(ct.left.count)}` : ''],
    ['오른발 접지 시간', gaitLiveValue('ms', ct.right?.mean_ms), ct.right ? `걸음 ${fmtInt(ct.right.count)}` : ''],
    ['좌우 접지 비대칭', isNum(gf.contact_time_asymmetry_pct) ? `${Number(gf.contact_time_asymmetry_pct).toFixed(1)}%` : '—', isNum(gf.contact_time_asymmetry_ms) ? `${Math.round(Number(gf.contact_time_asymmetry_ms))} ms 차이` : ''],
    ['양발 번갈아 간격', gaitLiveValue('ms', alt.mean_ms), `CV ${isNum(alt.cv) ? Number(alt.cv).toFixed(3) : '—'} · ${fmtInt(alt.count)}회`],
    ['뒤꿈치→발볼 (왼발)', gaitLiveValue('ms', hb.left?.mean_ms), `걸음 ${fmtInt(hb.left?.count)}`],
    ['뒤꿈치→발볼 (오른발)', gaitLiveValue('ms', hb.right?.mean_ms), `걸음 ${fmtInt(hb.right?.count)}`],
    ['같은 발 간격 (왼발)', gaitLiveValue('ms', si.left?.mean_ms), `CV ${isNum(si.left?.cv) ? Number(si.left.cv).toFixed(3) : '—'} · ${fmtInt(si.left?.count)}회`],
    ['같은 발 간격 (오른발)', gaitLiveValue('ms', si.right?.mean_ms), `CV ${isNum(si.right?.cv) ? Number(si.right.cv).toFixed(3) : '—'} · ${fmtInt(si.right?.count)}회`],
    ['정지 누적', isNum(gf.stationary_seconds) ? `${Number(gf.stationary_seconds).toFixed(1)}초` : '—', ''],
  ];
  return `<div class="row between"><div class="card-title">보행 특징</div><span class="pill gray">압력 기반 · 시연용 임계값</span></div>
    <div class="gait-grid mt-12">${items.map(([k, v, s]) => `<div class="gait-item"><h4>${esc(k)}</h4><div class="gait-value">${esc(v)}</div>${s ? `<div class="gait-note">${esc(s)}</div>` : ''}</div>`).join('')}</div>
    <p class="tiny muted mt-8">${esc(gf.note || '')}</p>`;
}

function initReplayForm() {
  const parts = state.replayCatalog?.participants || [];
  if (!parts.length) { state.replayForm = { simulId: null, file: null, speed: 4 }; return; }
  let simulId = state.replayForm?.simulId;
  if (!Number.isFinite(Number(simulId)) || !parts.some((p) => Number(p.participant_id) === Number(simulId))) {
    simulId = parts.some((p) => Number(p.participant_id) === 7) ? 7 : parts[0].participant_id;
  }
  const sim = parts.find((p) => Number(p.participant_id) === Number(simulId)) || parts[0];
  const files = sim.files || [];
  let file = state.replayForm?.file;
  if (!files.includes(file)) file = files[0] || null;
  const speed = [0.5, 1, 2, 4].includes(Number(state.replayForm?.speed)) ? Number(state.replayForm.speed) : 4;
  state.replayForm = { simulId: sim.participant_id, file, speed };
}
function renderReplayFormZone() {
  const el = document.getElementById('replay-form-zone');
  if (!el) return;
  const parts = state.replayCatalog?.participants || [];
  const rf = state.replayForm || { simulId: null, file: null, speed: 4 };
  const sim = parts.find((p) => Number(p.participant_id) === Number(rf.simulId)) || parts[0];
  const files = sim?.files || [];
  if (!parts.length) {
    el.innerHTML = `<div class="empty-state small">재생할 SIMUL 공개 데이터가 서버에 없습니다. 데이터를 준비한 뒤 다시 시도해 주세요.</div>`;
    return;
  }
  const pid = state.liveParticipant;
  el.innerHTML = `<form data-form="replay-start" autocomplete="off">
    <div class="replay-controls">
      <div class="field"><label for="replay-simul">SIMUL 참여자</label><select id="replay-simul" class="select" data-replay-simul>${parts.map((p) => `<option value="${esc(p.participant_id)}" ${Number(p.participant_id) === Number(rf.simulId) ? 'selected' : ''}>SIMUL ${String(p.participant_id).padStart(2, '0')}</option>`).join('')}</select></div>
      <div class="field"><label for="replay-file">파일</label><select id="replay-file" class="select" data-replay-file>${files.map((f) => `<option value="${esc(f)}" ${f === rf.file ? 'selected' : ''}>${esc(f)}</option>`).join('')}</select></div>
      <div class="field"><label for="replay-speed">재생 속도</label><select id="replay-speed" class="select" data-replay-speed>${[0.5, 1, 2, 4].map((s) => `<option value="${s}" ${Number(rf.speed) === s ? 'selected' : ''}>${s}×</option>`).join('')}</select></div>
      <div class="field"><label>반영 대상</label><div class="input" style="display:flex;align-items:center;background:var(--paper)">${esc(pid)} · ${esc(participantName(pid))}</div></div>
      <button class="btn" type="submit">${icon('activity')} 재생 시작</button>
    </div>
    <p class="tiny muted mt-8">SIMUL 공개 데이터는 IMU 전용(압력 없음)입니다. 정답 라벨은 모델 입력에 사용하지 않고 재생 평가용으로만 표시합니다. 재생 시작 후 이 화면의 실시간 영역이 1초마다 갱신됩니다.</p>
  </form>`;
}
function replayStateLabel(s) { return { idle: '준비됨', running: '재생 중', paused: '일시정지', stopped: '중지됨', finished: '완료됨', error: '오류' }[s] || s || '상태 없음'; }
function replayStateTone(s) { return s === 'running' ? 'green' : s === 'paused' ? 'amber' : s === 'error' ? 'red' : 'gray'; }
function updateReplayStatusZone() {
  const el = document.getElementById('replay-status-zone');
  if (!el) return;
  const st = state.replayStatus || {};
  const stateName = st.state || 'idle';
  const active = stateName === 'running' || stateName === 'paused';
  const buttons = [];
  if (stateName === 'running') buttons.push(`<button class="btn secondary small" data-action="replay-pause">${icon('clock')} 일시정지</button>`);
  if (stateName === 'paused') buttons.push(`<button class="btn small" data-action="replay-resume">${icon('activity')} 재개</button>`);
  if (active) buttons.push(`<button class="btn ghost small" data-action="replay-stop">${icon('close')} 재생 종료</button>`);
  el.innerHTML = `<div class="replay-status-line">
      <span class="pill ${replayStateTone(stateName)}">${esc(replayStateLabel(stateName))}</span>
      ${st.session_id ? `<span class="mono tiny">${esc(st.session_id)}</span>` : `<span class="tiny muted">아직 재생 세션이 없습니다.</span>`}
      ${st.participant_id ? `<span class="pill gray">대상 ${esc(st.participant_id)}</span>` : ''}
      ${isNum(st.simul_participant_id) ? `<span class="pill gray">SIMUL ${esc(st.simul_participant_id)}</span>` : ''}
      ${st.file ? `<span class="tiny mono">${esc(st.file)}</span>` : ''}
      ${st.session_id ? `<span class="tiny muted">${fmtInt(st.tick)} / ${fmtInt(st.total_ticks)} tick · ${fmtNum(st.current_time_sec, 1)}초 · ${fmtNum(st.speed, 1)}×</span>` : ''}
      ${st.evaluation_label ? `<span class="pill outline">평가 라벨(모델 입력 미사용): ${esc(st.evaluation_label)}</span>` : ''}
      ${st.last_error ? `<span class="pill red">오류: ${esc(st.last_error)}</span>` : ''}
    </div>
    ${buttons.length ? `<div class="form-actions">${buttons}</div>` : ''}
    <p class="tiny muted mt-8">${esc(st.evaluation_note || '정답 라벨은 모델 입력에 사용하지 않고 재생 평가용으로만 표시')}</p>`;
}
function renderLivePage() {
  const pid = state.liveParticipant;
  const assigned = state.account?.assigned_participant_ids || ['A', 'B', 'C'];
  const tabs = assigned.map((id) => `<a class="btn ${id === pid ? '' : 'ghost'} small" href="#/live/${encodeURIComponent(id)}">${esc(id)} · ${esc(participantName(id))}</a>`).join('');
  app.innerHTML = appShell(`<section class="page">
    <div class="breadcrumb"><a href="#/dashboard">대시보드</a>${icon('chevron_right')}<span>실시간 슬리퍼 · ${esc(pid)}</span></div>
    <div class="page-head">
      <div><h1>스마트 슬리퍼 실시간 관찰</h1><p class="sub">${esc(participantName(pid))} · 1초마다 서버의 최신 센서 스냅샷을 확인합니다. 데이터가 없는 상태와 움직이지 않는 상태를 구분해 보여드립니다.</p></div>
      <div class="row">${tabs}</div>
    </div>
    <div id="live-fall-zone"></div>
    <div class="replay-panel mt-16">
      <div class="row between"><div><div class="card-title">SIMUL 공개 데이터 재생</div><div class="card-sub">복지사 전용 · IMU 전용 공개 데이터를 실시간 슬리퍼 화면으로 재생합니다. 압력·걸음 수·규칙 비교는 제공되지 않습니다.</div></div><span class="pill blue">source = simul_public_replay</span></div>
      <div id="replay-form-zone" class="mt-12"></div>
      <div id="replay-status-zone" class="mt-12"></div>
    </div>
    <div id="live-summary"></div>
    <div class="live-grid">
      <div class="chart-stack">
        <div class="card" id="live-current"></div>
        <div class="card" id="live-models"></div>
        <div class="card" id="live-imu"></div>
        <div class="card" id="live-pressure"></div>
      </div>
      <div class="chart-stack">
        <div class="card" id="live-slipper"></div>
        <div class="card" id="live-quality"></div>
        <div class="card" id="live-gait"></div>
      </div>
    </div>
    <p class="footer-note">실시간 상태 라벨은 서버의 <span class="mono">display.label</span>을 그대로 표시합니다. 예측 보류·연결 끊김·측정 중단 시 이전 예측을 현재 상태처럼 사용하지 않습니다. 압력 그림은 실제 부착된 뒤꿈치·발볼 두 지점만 표시하며 발바닥 전체 압력 분포를 생성하지 않습니다.</p>
  </section>`, 'live');
  renderReplayFormZone();
  updateReplayStatusZone();
  updateLiveZones(state.realtimePayload);
}
function updateLiveZones(payload) {
  if (state.page?.name !== 'live') return;
  const pid = state.liveParticipant;
  const p = payload && payload.role === 'social_worker' ? (payload.participants || []).find((x) => x.participant_id === pid) : null;
  const rt = p?.realtime || null;
  const fe = p?.fall_event || null;
  updateFallZone(document.getElementById('live-fall-zone'), fe, { role: 'social_worker', name: participantName(pid), participantId: pid });
  setHTMLById('live-summary', renderLiveSummary(rt));
  setHTMLById('live-current', renderLiveCurrent(rt));
  setHTMLById('live-models', renderLiveModels(rt));
  setHTMLById('live-imu', renderLiveImu(rt));
  setHTMLById('live-pressure', renderLivePressureChart(rt));
  setHTMLById('live-slipper', renderLiveSlipper(rt));
  setHTMLById('live-quality', renderLiveQuality(rt));
  setHTMLById('live-gait', renderLiveGait(rt));
}
async function loadLivePage(route, token) {
  if (state.account?.role !== 'social_worker') { navigate(homeHash(state.account), true); return; }
  const assigned = state.account.assigned_participant_ids || [];
  let pid = route.params.id && assigned.includes(route.params.id) ? route.params.id : (assigned.includes(state.liveParticipant) ? state.liveParticipant : assigned[0]);
  if (!pid) { renderErrorPage('배정된 참여자가 없습니다', '실시간 슬리퍼를 볼 수 있는 담당 참여자가 없습니다.', { retry: false }); return; }
  state.liveParticipant = pid;
  state.page = { name: 'live', intervals: [], onRealtime: (payload) => updateLiveZones(payload) };
  app.innerHTML = appShell(loadingBlock('실시간 슬리퍼 화면을 준비하는 중입니다…'), 'live');
  try {
    const [catalog, status] = await Promise.all([api('/api/replay/catalog'), api('/api/replay/status')]);
    if (token !== state.routeSeq) return;
    state.replayCatalog = catalog;
    state.replayStatus = status;
    try { state.dashboard = await api('/api/dashboard'); } catch { /* 이름 표시는 참여자 ID로 대체 */ }
    if (token !== state.routeSeq) return;
    initReplayForm();
    renderLivePage();
    startPolling();
    pageInterval(async () => {
      if (state.page?.name !== 'live' || !state.account) return;
      try {
        const st = await api('/api/replay/status');
        state.replayStatus = st;
        updateReplayStatusZone();
      } catch (e) { if (e.status === 401) return; }
    }, 1000);
  } catch (err) {
    if (token !== state.routeSeq || err.status === 401) return;
    renderErrorPage('실시간 슬리퍼 화면을 불러오지 못했습니다', err.message, { retry: true });
  }
}

/* ---------- actions ---------- */
async function loadAccounts() {
  try {
    const d = await api('/api/demo/accounts', { noAuthRedirect: true });
    state.accounts = Array.isArray(d.accounts) ? d.accounts : [];
    state.accountsError = null;
  } catch (err) {
    state.accounts = [];
    state.accountsError = err.message || '시연 계정을 불러오지 못했습니다.';
  }
}
async function runAction(key, el, fn) {
  if (state.busy[key]) return;
  state.busy[key] = true;
  const isBtn = el && el.tagName === 'BUTTON';
  if (isBtn) el.disabled = true;
  try { await fn(); }
  catch (err) {
    if (err && err.status !== 401) toast(err.message || '요청을 처리하지 못했습니다.', 'error');
  }
  finally {
    state.busy[key] = false;
    if (isBtn && el.isConnected) el.disabled = false;
  }
}
function resetLocalSessionState() {
  stopPolling();
  clearPageTimers();
  state.routeSeq += 1;
  state.account = null;
  state.page = null;
  state.dashboard = null;
  state.detail = null;
  state.elder = null;
  state.guardian = null;
  state.realtimePayload = null;
  state.welfare = null;
  state.welfareError = null;
  state.welfareSelected = new Set();
  state.welfarePid = null;
  state.replayCatalog = null;
  state.replayStatus = null;
  state.replayForm = null;
  state.drafts = {};
  state.busy = {};
  state.dash = { search: '', filter: 'all', sort: 'priority' };
  state.pollError = null;
}

function login(accountId, el) {
  if (!accountId) return;
  runAction(`login:${accountId}`, el, async () => {
    const res = await api('/api/login', { method: 'POST', body: { account_id: accountId }, noAuthRedirect: true });
    resetLocalSessionState();
    state.account = res.account;
    toast(`${res.account.display_name || res.account.id}님으로 로그인했습니다.`);
    navigate(homeHash(res.account));
  });
}
function logout(el) {
  runAction('logout', el, async () => {
    try { await api('/api/logout', { method: 'POST', body: {}, noAuthRedirect: true }); }
    catch (err) { if (err.status !== 401) throw err; }
    resetLocalSessionState();
    toast('로그아웃했습니다.');
    if (window.location.hash && window.location.hash !== '#/') window.location.hash = '#/';
    else renderLanding();
  });
}

function elderRespond(response, el) {
  const ov = state.elder;
  const pid = ov?.account?.participant_id || ov?.participant?.id || '';
  const dkey = `elder_msg_${pid}`;
  const message = String(DRAFT(dkey, '') || '').trim();
  runAction(`elder:${response}`, el, async () => {
    const res = await api('/api/elder/respond', { method: 'POST', body: { response_type: response, message } });
    delete state.drafts[dkey];
    const msg = response === 'ok' ? '괜찮다고 전달했습니다.' : response === 'help_request' ? '담당 복지사에게 도움 요청을 전달했습니다.' : '도움이 필요하다고 전달했습니다. 담당 복지사에게 전달돼요.';
    toast(msg);
    try { await refreshElderAll(); }
    catch (err) {
      if (err.status === 403 || err.status === 409) toast(err.message || '응답을 저장하지 못했습니다.', 'warn');
      else throw err;
    }
  });
}

function guardianRespond(caseId, response, el) {
  if (!caseId || !response) return;
  if (response === 'decline_sharing' && !window.confirm('공유를 중단하면 보호자 화면에서 어르신의 기록을 더 이상 볼 수 없습니다. 계속할까요?')) return;
  const dkey = `guardian_msg_${caseId}`;
  const message = String(DRAFT(dkey, '') || '').trim();
  runAction(`guardian:${response}`, el, async () => {
    const res = await api(`/api/cases/${encodeURIComponent(caseId)}/guardian-response`, { method: 'POST', body: { response_type: response, message } });
    delete state.drafts[dkey];
    if (res.duplicate) toast('이미 같은 응답을 보냈습니다.');
    else if (response === 'ok') toast('괜찮다고 응답했습니다.');
    else if (response === 'decline_sharing') toast('공유 중단 의사를 전달했습니다.');
    else toast('걱정된다는 응답을 복지사 확인 요청으로 전달했습니다.');
    try { await refreshGuardianAll(); }
    catch (err) {
      if (err.status === 403) {
        stopPolling(); clearPageTimers(); state.page = null;
        renderErrorPage('공유가 중단되었어요', err.message || '공유 동의가 비활성화되어 보호자 화면을 볼 수 없습니다.', { retry: false });
        return;
      }
      throw err;
    }
  });
}

function caseConfirm(caseId, el) {
  if (!caseId) return;
  runAction(`case-confirm:${caseId}`, el, async () => {
    const res = await api(`/api/cases/${encodeURIComponent(caseId)}/confirm`, { method: 'POST', body: { note: '보호자 응답 확인' } });
    toast(res.duplicate ? '이미 확인된 응답입니다.' : '보호자 응답을 확인했습니다. 이제 상담을 저장할 수 있습니다.');
    await reloadDetailAfterAction();
  });
}
function saveConsultation(form, el) {
  const cid = form?.dataset?.case;
  if (!cid) return;
  const key = (n) => `${n}_${cid}`;
  const text = String(DRAFT(key('consult_text'), '') || '').trim();
  const desired = String(DRAFT(key('consult_desired'), '') || '').trim();
  const usage = String(DRAFT(key('consult_usage'), 'unknown') || 'unknown');
  const recontact = String(DRAFT(key('consult_recontact'), '') || '').trim();
  if (!text) { toast('상담 내용을 입력해 주세요.', 'warn'); const ta = form.querySelector('textarea'); if (ta) ta.focus(); return; }
  if (!['unknown', 'currently_using', 'not_using'].includes(usage)) { toast('서비스 이용 여부를 확인해 주세요.', 'warn'); return; }
  runAction(`consult-save:${cid}`, el, async () => {
    const res = await api(`/api/cases/${encodeURIComponent(cid)}/consultation`, { method: 'POST', body: { consultation_text: text, desired_support: desired, recontact_date: recontact || null, service_usage_status: usage } });
    ['consult_text', 'consult_desired', 'consult_usage', 'consult_recontact'].forEach((n) => delete state.drafts[key(n)]);
    toast(res.duplicate ? '이미 같은 내용이 저장되어 있습니다.' : '상담을 저장했습니다.');
    await reloadDetailAfterAction();
  });
}
function planRecontact(caseId, el) {
  if (!caseId) return;
  const cons = state.detail?.caseDetail?.consultation;
  let date = String(DRAFT(`consult_recontact_${caseId}`, '') || '').trim();
  if (!date) date = cons?.recontact_date || '';
  if (!date) { toast('재연락 예정일을 먼저 입력해 주세요.', 'warn'); const inp = document.querySelector(`[data-draft="consult_recontact_${caseId}"]`); if (inp) inp.focus(); return; }
  runAction(`recontact:${caseId}`, el, async () => {
    const res = await api(`/api/cases/${encodeURIComponent(caseId)}/recontact`, { method: 'POST', body: { recontact_date: date } });
    toast(res.duplicate ? '이미 같은 날짜로 재연락이 등록되어 있습니다.' : `재연락 예정일을 ${fmtDate(res.recontact_date || date)}로 등록했습니다.`);
    await reloadDetailAfterAction();
  });
}
function attachWelfare(el) {
  const cid = el.dataset.case;
  const lookup = el.dataset.lookup;
  const keys = Array.from(state.welfareSelected);
  if (!cid) { toast('상담 건이 열려야 복지 근거를 연결할 수 있습니다.', 'warn'); return; }
  if (!lookup || !keys.length) { toast('연결할 복지 자료를 먼저 선택해 주세요.', 'warn'); return; }
  runAction(`welfare-attach:${cid}`, el, async () => {
    const res = await api(`/api/cases/${encodeURIComponent(cid)}/welfare-evidence`, { method: 'POST', body: { lookup_id: lookup, card_keys: keys } });
    state.welfareSelected = new Set();
    toast(`복지 근거 ${res.attached?.length || keys.length}건을 상담에 연결했습니다.`);
    await reloadDetailAfterAction();
  });
}
function searchWelfare(form, el) {
  const pid = state.detail?.pid;
  if (!pid) return;
  const region = String(DRAFT(`welfare_region_${pid}`, '') || '').trim() || '서울 중구';
  const keyword = String(DRAFT(`welfare_keyword_${pid}`, '') || '').trim() || '식사 지원';
  const scenarioRaw = String(DRAFT(`welfare_scenario_${pid}`, 'normal') || 'normal');
  const scenario = ['normal', 'empty', 'missing_detail', 'auth_fail', 'partial'].includes(scenarioRaw) ? scenarioRaw : 'normal';
  const datasetRaw = String(DRAFT(`welfare_dataset_${pid}`, 'auto') || 'auto');
  const dataset = ['auto', 'real'].includes(datasetRaw) ? datasetRaw : 'auto';
  state.drafts[`welfare_region_${pid}`] = region;
  state.drafts[`welfare_keyword_${pid}`] = keyword;
  state.drafts[`welfare_scenario_${pid}`] = scenario;
  state.drafts[`welfare_dataset_${pid}`] = dataset;
  runAction('welfare-search', el, async () => {
    try {
      const res = await api(`/api/welfare/search?${paramsFromQuery(region, keyword, scenario, dataset)}`);
      state.welfare = res;
      state.welfareError = null;
      state.welfarePid = pid;
      state.welfareSelected = new Set();
      refreshDetailView();
      if (Array.isArray(res.cards) && res.cards.length) toast(`복지정보 ${res.cards.length}건을 찾았습니다.`);
      else toast('복지 조회 결과가 없습니다. 상담 저장은 계속할 수 있습니다.', 'warn');
    } catch (err) {
      if (err.status === 401) throw err;
      state.welfareError = err.message || '복지 조회에 실패했습니다.';
      state.welfare = null;
      state.welfarePid = pid;
      state.welfareSelected = new Set();
      refreshDetailView();
      toast('복지 조회에 실패했습니다. 상담 저장은 계속할 수 있습니다.', 'warn');
    }
  });
}

function updateWelfareSelectionUI() {
  document.querySelectorAll('[data-welfare-card]').forEach((cb) => {
    const card = cb.closest('.welfare-card');
    if (card) card.classList.toggle('selected', cb.checked);
  });
  const btn = document.querySelector('[data-action="welfare-attach"]');
  if (btn) {
    const n = state.welfareSelected.size;
    btn.disabled = !(btn.dataset.case && btn.dataset.lookup && n > 0);
    btn.textContent = `선택한 자료를 상담 근거로 연결${n ? ` (${n})` : ''}`;
  }
}

function startReplay(el) {
  const rf = state.replayForm;
  if (!rf || !rf.file) { toast('재생할 SIMUL 파일이 없습니다.', 'warn'); return; }
  runAction('replay:start', el, async () => {
    const st = await api('/api/replay/start', { method: 'POST', body: { participant_id: state.liveParticipant, simul_participant_id: Number(rf.simulId), file: rf.file, speed: Number(rf.speed) } });
    state.replayStatus = st;
    updateReplayStatusZone();
    toast(st.state === 'running' ? `SIMUL 공개 데이터 재생을 시작했습니다. (대상 ${state.liveParticipant})` : `재생 요청 결과: ${replayStateLabel(st.state)}`);
    try { await fetchRealtimeAndApply(); }
    catch (e) { if (e.status !== 401) setPollStatus('실시간 연결이 끊겼습니다. 다시 연결하는 중입니다…'); }
  });
}
function replayAction(action, el) {
  runAction(`replay:${action}`, el, async () => {
    const st = await api(`/api/replay/${action}`, { method: 'POST', body: {} });
    state.replayStatus = st;
    updateReplayStatusZone();
    toast(action === 'pause' ? '재생을 일시정지했습니다.' : action === 'resume' ? '재생을 재개했습니다.' : '재생을 종료했습니다.');
    try { await fetchRealtimeAndApply(); }
    catch (e) { if (e.status !== 401) setPollStatus('실시간 연결이 끊겼습니다. 다시 연결하는 중입니다…'); }
  });
}

async function refreshAfterFallAction() {
  const role = state.account?.role;
  if (!role) return;
  try {
    if (role === 'social_worker') {
      if (state.page?.name === 'dashboard') await refreshDashboardAll();
      else await fetchRealtimeAndApply();
    } else if (role === 'elder') await refreshElderAll();
    else if (role === 'guardian') await refreshGuardianAll();
  } catch (err) {
    if (err.status === 401) return;
    if (err.status === 403 && role === 'guardian' && state.page?.name === 'guardian') {
      stopPolling(); clearPageTimers(); state.page = null;
      renderErrorPage('공유가 중단되었어요', err.message || '공유 동의가 비활성화되어 보호자 화면을 볼 수 없습니다.', { retry: false });
      return;
    }
    setPollStatus(err.status === 0 ? '실시간 연결이 끊겼습니다. 다시 연결하는 중입니다…' : '');
  }
}
function fallAction(action, dataset, el) {
  const participant = dataset.participant || 'A';
  const eventId = dataset.eventId || '';
  const responseType = dataset.response || '';
  runAction(`fall:${action}:${eventId || participant}`, el, async () => {
    let result = null;
    let msg = '';
    if (action === 'fall-trigger') {
      result = await api('/api/fall-events', { method: 'POST', body: { participant_id: participant } });
      if (result && result.event_id && result.status === 'completed') {
        // 완료된 시연 이벤트가 내부적으로 활성 슬롯을 잡고 있으면 먼저 다음 시연을 준비한 뒤 새로 시작한다.
        await api('/api/fall-events/reset', { method: 'POST', body: { participant_id: participant } });
        result = await api('/api/fall-events', { method: 'POST', body: { participant_id: participant } });
      }
      msg = result.duplicate ? '이미 진행 중인 가상 낙상 시연이 있어 기존 이벤트를 표시합니다.' : '가상 낙상 시연을 시작했습니다. 본인 안부 확인을 기다립니다.';
    } else if (action === 'fall-reset') {
      result = await api('/api/fall-events/reset', { method: 'POST', body: { participant_id: participant } });
      msg = '가상 낙상 시연을 초기화했습니다. 다음 시연을 시작할 수 있습니다.';
    } else if (action === 'fall-handoff') {
      result = await api(`/api/fall-events/${encodeURIComponent(eventId)}/handoff`, { method: 'POST', body: { reason: 'manual_social_worker_handoff' } });
      msg = '담당 복지사 인계로 전환했습니다.';
    } else if (action === 'fall-ack') {
      result = await api(`/api/fall-events/${encodeURIComponent(eventId)}/acknowledge`, { method: 'POST', body: {} });
      msg = '낙상 시연 이벤트를 접수했습니다. 상황을 확인한 뒤 처리 완료해 주세요.';
    } else if (action === 'fall-complete') {
      result = await api(`/api/fall-events/${encodeURIComponent(eventId)}/complete`, { method: 'POST', body: {} });
      try {
        await api('/api/fall-events/reset', { method: 'POST', body: { participant_id: result.participant_id || participant } });
        msg = '낙상 시연 이벤트를 처리 완료하고 다음 시연을 준비했습니다.';
      } catch (resetErr) {
        if (resetErr.status === 401) throw resetErr;
        msg = '낙상 시연 이벤트를 처리 완료했습니다.';
      }
    } else if (action === 'fall-elder-respond') {
      if (!eventId || !responseType) return;
      result = await api(`/api/fall-events/${encodeURIComponent(eventId)}/elder-response`, { method: 'POST', body: { response_type: responseType, message: responseType === 'ok' ? '괜찮아요' : '도움이 필요해요' } });
      msg = responseType === 'ok' ? '괜찮다고 전달했습니다.' : '도움 요청을 담당 복지사에게 전달했습니다.';
    } else if (action === 'fall-guardian-respond') {
      if (!eventId || !responseType) return;
      const message = String(DRAFT(`fall_msg_${eventId}`, '') || '').trim();
      result = await api(`/api/fall-events/${encodeURIComponent(eventId)}/guardian-response`, { method: 'POST', body: { response_type: responseType, message } });
      delete state.drafts[`fall_msg_${eventId}`];
      msg = responseType === 'ok' ? '괜찮다고 응답했습니다.' : '확인이 필요하다는 응답을 복지사에게 전달했습니다.';
    } else return;
    if (result?.duplicate) msg = `이미 처리된 요청입니다. ${msg}`;
    toast(msg);
    await refreshAfterFallAction();
  });
}

function onAppClick(e) {
  const el = e.target.closest('[data-action]');
  if (!el) return;
  if (el.tagName === 'BUTTON' && el.disabled) return;
  const action = el.dataset.action;
  const ds = el.dataset;
  switch (action) {
    case 'login': login(ds.account, el); break;
    case 'logout': logout(el); break;
    case 'reload-accounts': runAction('accounts', el, async () => { await loadAccounts(); renderLanding(); }); break;
    case 'retry-page': applyRoute(); break;
    case 'detail-tab': switchDetailTab(ds.tab); break;
    case 'dashboard-refresh': runAction('dash-refresh', el, async () => { await refreshDashboardAll(); toast('대시보드를 새로고침했습니다.'); }); break;
    case 'fall-trigger': fallAction('fall-trigger', ds, el); break;
    case 'fall-reset': fallAction('fall-reset', ds, el); break;
    case 'fall-handoff': fallAction('fall-handoff', ds, el); break;
    case 'fall-ack': fallAction('fall-ack', ds, el); break;
    case 'fall-complete': fallAction('fall-complete', ds, el); break;
    case 'fall-elder-respond': fallAction('fall-elder-respond', ds, el); break;
    case 'fall-guardian-respond': fallAction('fall-guardian-respond', ds, el); break;
    case 'elder-respond': elderRespond(ds.response, el); break;
    case 'guardian-respond': guardianRespond(ds.case, ds.response, el); break;
    case 'case-confirm': caseConfirm(ds.case, el); break;
    case 'plan-recontact': planRecontact(ds.case, el); break;
    case 'welfare-attach': attachWelfare(el); break;
    case 'replay-pause': replayAction('pause', el); break;
    case 'replay-resume': replayAction('resume', el); break;
    case 'replay-stop': replayAction('stop', el); break;
    default: break;
  }
}
function onAppSubmit(e) {
  const form = e.target.closest('form[data-form]');
  if (!form) return;
  e.preventDefault();
  const submitter = e.submitter || form.querySelector('button[type="submit"]');
  if (form.dataset.form === 'consultation-save') saveConsultation(form, submitter);
  else if (form.dataset.form === 'welfare-search') searchWelfare(form, submitter);
  else if (form.dataset.form === 'replay-start') startReplay(submitter);
}
function onAppInput(e) {
  const el = e.target;
  if (el.matches('[data-draft]')) state.drafts[el.dataset.draft] = el.value;
  if (el.matches('[data-dash-search]')) {
    state.dash.search = el.value;
    setHTMLById('dash-list', renderDashListHTML());
  }
}
function onAppChange(e) {
  const el = e.target;
  if (el.matches('[data-draft]')) state.drafts[el.dataset.draft] = el.value;
  if (el.matches('[data-dash-filter]')) { state.dash.filter = el.value; setHTMLById('dash-list', renderDashListHTML()); }
  if (el.matches('[data-dash-sort]')) { state.dash.sort = el.value; setHTMLById('dash-list', renderDashListHTML()); }
  if (el.matches('[data-welfare-card]')) {
    if (el.checked) state.welfareSelected.add(el.dataset.welfareCard);
    else state.welfareSelected.delete(el.dataset.welfareCard);
    updateWelfareSelectionUI();
  }
  if (el.matches('[data-replay-simul]')) {
    const id = Number(el.value);
    state.replayForm.simulId = id;
    const sim = (state.replayCatalog?.participants || []).find((p) => Number(p.participant_id) === id);
    state.replayForm.file = sim?.files?.[0] || null;
    renderReplayFormZone();
  }
  if (el.matches('[data-replay-file]')) state.replayForm.file = el.value;
  if (el.matches('[data-replay-speed]')) state.replayForm.speed = Number(el.value);
}

async function mountLiveRoute(route, token) {
  if (state.account?.role !== 'social_worker') { navigate(homeHash(state.account), true); return; }
  const nextPid = route.params.id || null;
  const assigned = state.account.assigned_participant_ids || [];
  const pid = nextPid && assigned.includes(nextPid) ? nextPid : (assigned.includes(state.liveParticipant) ? state.liveParticipant : assigned[0]);
  if (pid && pid !== state.liveParticipant) { state.liveParticipant = pid; state.replayForm = null; }
  await loadLivePage({ ...route, params: { ...route.params, id: pid } }, token);
}

async function applyRoute() {
  const route = parseRoute();
  const token = ++state.routeSeq;
  clearPageTimers();
  stopPolling();
  state.page = null;
  state.route = route;
  if (!state.account) {
    if (route.name !== 'landing') { /* 로그인 전 딥링크는 로그인 화면에서 계정 선택 후 이동 */ }
    renderLanding();
    return;
  }
  const role = state.account.role;
  const home = homeHash(state.account);
  if (route.name === 'landing') {
    if (window.location.hash !== home) window.location.hash = home;
    else applyRoute();
    return;
  }
  if (route.name === 'notfound') { renderErrorPage('페이지를 찾을 수 없습니다', '주소를 확인하거나 아래 버튼으로 돌아가 주세요.', { retry: false }); return; }
  if (route.name === 'dashboard' && role !== 'social_worker') { toast('복지사 계정에서만 대시보드를 볼 수 있습니다.', 'warn'); navigate(home, true); return; }
  if (route.name === 'elder' && role !== 'elder') { toast('어르신 계정에서만 이 화면을 볼 수 있습니다.', 'warn'); navigate(home, true); return; }
  if (route.name === 'guardian' && role !== 'guardian') { toast('보호자 계정에서만 이 화면을 볼 수 있습니다.', 'warn'); navigate(home, true); return; }
  if (route.name === 'live' && role !== 'social_worker') { toast('실시간 슬리퍼 화면은 복지사 계정에서만 사용할 수 있습니다.', 'warn'); navigate(home, true); return; }
  switch (route.name) {
    case 'dashboard': await loadDashboardPage(token); break;
    case 'elder': await loadElderPage(token); break;
    case 'guardian': await loadGuardianPage(token); break;
    case 'participants': await loadDetailPage(route, token); break;
    case 'live': await mountLiveRoute(route, token); break;
    default: renderErrorPage('페이지를 찾을 수 없습니다', '주소를 확인해 주세요.', { retry: false }); break;
  }
}

async function boot() {
  app.addEventListener('click', onAppClick);
  app.addEventListener('submit', onAppSubmit);
  app.addEventListener('input', onAppInput);
  app.addEventListener('change', onAppChange);
  window.addEventListener('hashchange', () => { applyRoute(); });
  await loadAccounts();
  try {
    const me = await api('/api/me', { noAuthRedirect: true });
    if (me?.account) state.account = me.account;
  } catch { state.account = null; }
  await applyRoute();
}
boot();
