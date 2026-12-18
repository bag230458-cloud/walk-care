/* 효자신 v3 연동 웹 — 로그인 (실서버 /auth/login + 시연 통합/로컬 빠른 로그인) */
(function () {
  "use strict";
  const HY = window.HY;
  const esc = HY.esc;

  const ROLES = [
    { key: "elder", label: "어르신", desc: "오늘 걸음과 슬리퍼 상태를 확인해요", icon: "smile" },
    { key: "guardian", label: "보호자", desc: "승인된 추천 서비스 알림과 신청을 확인해요", icon: "heart" },
    { key: "worker", label: "담당 복지사", desc: "대상자·지역 위험도·AI 추천 검토를 확인해요", icon: "shield" },
    { key: "admin", label: "시연 관리자", desc: "시연 초기화·기기 관리용 대상자 조회", icon: "sliders" },
  ];
  // 시연 통합 로그인(아이디 admin + 선택한 역할) → 역할별 대표 시연 계정
  const ROLE_ACCOUNTS = { elder: "elder2", guardian: "guardian1", worker: "worker1", admin: "admin1" };
  const isLocalDemo = ["127.0.0.1", "localhost", "::1"].includes(location.hostname);

  HY.views.login = {
    async mount(root) {
      const cfg = HY.cfg || {};
      const accounts = cfg.demoAccounts || [];
      let activeRole = "worker";
      let busy = false;

      root.innerHTML = `
        <div class="login-screen">
          <div class="login-box v3-login-box">
            <div class="login-brand">
              <span class="logo-mark">${HY.icon("logo", 36)}</span>
              <h1>효자신</h1>
              <p class="login-tagline">신기만 하면 안부를 챙기는 효자</p>
              <p class="login-intro">신규 백엔드(telescopefish-backend-v3) 연동 화면이에요.<br />역할별 계정으로 로그인해 실제 연동 데이터를 확인해 보세요.</p>
            </div>

            <div class="role-select v3-role-select" role="tablist" aria-label="역할 선택">
              ${ROLES.map(
                (r) => `<button type="button" role="tab" class="role-card ${r.key === activeRole ? "active" : ""}" data-role="${r.key}" aria-selected="${r.key === activeRole}">
                  <span class="role-card-ico">${HY.icon(r.icon, 22)}</span>
                  <span class="role-card-text"><strong>${esc(r.label)}</strong><span>${esc(r.desc)}</span></span>
                  <span class="role-card-check">${HY.icon("check", 14)}</span>
                </button>`
              ).join("")}
            </div>

            <div class="demo-box">
              <div class="demo-box-head">
                <span class="demo-box-title">시연 계정으로 빠르게 로그인</span>
                <span class="badge badge-demo">로컬 시연 전용</span>
              </div>
              <div class="demo-account-list" id="demo-account-list"></div>
              <p class="login-hint">${isLocalDemo ? "로컬 시연: 위 역할을 고른 뒤 아이디 <code>admin</code> · 비밀번호 <code>admin</code>으로 로그인하거나, 아래 시연 계정을 누르면 바로 로그인돼요." : "위 역할을 고른 뒤 아이디 <code>admin</code> · 비밀번호 <code>admin</code>으로 시연에 로그인해요. 실제 계정은 아이디·비밀번호로 직접 로그인해 주세요."}</p>
              <p class="login-hint">공개 시연 데이터는 다른 방문자와 공유되니 개인정보는 입력하지 마세요. 실측 데이터는 실제 계정으로 로그인해 주세요.</p>
            </div>

            <form class="v3-login-form" id="v3-login-form" novalidate>
              <p class="v3-login-form-title">아이디·비밀번호로 로그인</p>
              <div class="v3-login-fields">
                <label class="field"><span>아이디</span><input class="input" id="login-username" name="username" type="text" autocomplete="username" placeholder="${isLocalDemo ? "admin 또는 시연 계정 아이디" : "아이디"}" required /></label>
                <label class="field"><span>비밀번호</span><input class="input" id="login-password" name="password" type="password" autocomplete="current-password" placeholder="비밀번호" required /></label>
              </div>
              <p class="v3-login-error" id="login-error" role="alert" hidden></p>
              <button type="submit" class="btn btn-primary btn-block btn-lg v3-primary-action" id="login-submit">${HY.icon("logout", 18)}로그인</button>
            </form>

            <p class="login-foot">실서버 연동: 로그인·대상자·지역 위험도·어르신 오늘 정보<br />${cfg.exampleMode === false ? "AI 추천 검토·복지사 승인·보호자 신청·실시간 센서 조회까지 신규 백엔드에 연결돼 있어요." : "추천 검토·승인·보호자 신청은 예시 모드로 동작해요."}</p>
          </div>
        </div>`;

      const listEl = root.querySelector("#demo-account-list");
      const errorEl = root.querySelector("#login-error");

      function showError(message) {
        if (!errorEl) return;
        errorEl.hidden = !message;
        errorEl.textContent = message || "";
      }

      function renderAccounts() {
        const list = accounts.filter((a) => a.role === activeRole);
        if (!list.length) {
          listEl.innerHTML = `<p class="muted-text">이 역할의 시연 계정이 없어요.</p>`;
          return;
        }
        listEl.innerHTML = list
          .map((a) => {
            const initial = a.role === "worker" ? "복" : a.role === "admin" ? "관" : a.role === "guardian" ? "보" : "어";
            return `
              <button type="button" class="demo-account" data-username="${esc(a.username)}">
                <span class="avatar avatar-${esc(a.role === "worker" ? "social_worker" : a.role)}">${esc(initial)}</span>
                <span class="demo-account-text"><strong>${esc(a.label)} <small>(${esc(a.username)})</small></strong><span>${esc(a.desc)}</span></span>
                ${HY.icon("chevronRight", 18)}
              </button>`;
          })
          .join("");
        HY.qsa(".demo-account", listEl).forEach((btn) => {
          btn.addEventListener("click", () => {
            const username = btn.dataset.username;
            if (isLocalDemo) {
              doLogin(username, "", btn, { local_demo: true }, username);
              return;
            }
            const u = root.querySelector("#login-username");
            const p = root.querySelector("#login-password");
            if (u) u.value = username;
            if (p) p.focus();
            showError("");
            HY.toast("아이디를 입력했어요. 비밀번호를 입력해 주세요.", "info");
          });
        });
      }

      async function doLogin(username, password, btn, extraBody, sessionUsername) {
        if (busy) return;
        const u = (username || "").trim();
        const p = password || "";
        const localQuick = !!(extraBody && extraBody.local_demo);
        if (!localQuick && (!u || !p)) {
          showError("아이디와 비밀번호를 모두 입력해 주세요.");
          return;
        }
        busy = true;
        showError("");
        try {
          await HY.withBusy(btn, async () => {
            let body;
            let mappedUsername = sessionUsername || u;
            if (localQuick) {
              body = { username: u, local_demo: true };
            } else if (u === "admin") {
              // 시연 통합 로그인: 선택한 역할의 대표 시연 계정으로 매핑 (프록시가 실제 자격증명으로 변환)
              body = { username: "admin", password: p, role: activeRole };
              mappedUsername = ROLE_ACCOUNTS[activeRole] || u;
            } else {
              body = { username: u, password: p };
            }
            const res = await HY.api("/auth/login", { method: "POST", body, noAuth: true, skipAuthRedirect: true });
            HY.session.set({ token: res.token, role: res.role, user_id: res.user_id, elder_id: res.elder_id, username: mappedUsername });
            const account = await HY.loadMe();
            HY.onLoggedIn(account);
          });
        } catch (err) {
          const msg = err && err.status === 401 ? "아이디 또는 비밀번호가 올바르지 않아요." : HY.errorText(err);
          showError(msg);
          HY.toast(msg, "error");
        } finally {
          busy = false;
        }
      }

      HY.qsa(".role-card", root).forEach((card) => {
        card.addEventListener("click", () => {
          activeRole = card.dataset.role;
          HY.qsa(".role-card", root).forEach((c) => {
            const on = c.dataset.role === activeRole;
            c.classList.toggle("active", on);
            c.setAttribute("aria-selected", on ? "true" : "false");
          });
          renderAccounts();
        });
      });
      renderAccounts();

      const form = root.querySelector("#v3-login-form");
      form.addEventListener("submit", (ev) => {
        ev.preventDefault();
        const btn = root.querySelector("#login-submit");
        doLogin(root.querySelector("#login-username").value, root.querySelector("#login-password").value, btn);
      });

      return { destroy() {} };
    },
  };
})();
