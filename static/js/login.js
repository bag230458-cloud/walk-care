/* 효자신 — 시작 화면 (역할 선택 + 시연 계정) */
(function () {
  "use strict";
  const HY = window.HY;
  const esc = HY.esc;

  const ROLES = [
    { key: "elder", label: "어르신", desc: "오늘 걸음을 보고 안부에 답해요", icon: "smile" },
    { key: "guardian", label: "보호자", desc: "안부 요청을 받고 답해요", icon: "heart" },
    { key: "social_worker", label: "담당 복지사", desc: "먼저 연락할 분을 확인해요", icon: "shield" },
  ];

  HY.views.login = {
    async mount(root) {
      root.innerHTML = `<div class="boot-screen"><span class="logo-mark"><span class="spinner light"></span></span><p class="boot-note">잠시만 기다려 주세요…</p></div>`;
      let accounts = [];
      let demo = { label: "가상 시연" };
      try {
        const data = await HY.api("/api/demo/accounts", { skipAuthRedirect: true });
        accounts = data.accounts || [];
        demo = data.demo || demo;
      } catch (err) {
        root.innerHTML = `<div class="fatal-screen"><h1>서버에 연결할 수 없어요</h1><p>${esc(err.message)}</p><button class="btn btn-primary" onclick="location.reload()">다시 시도</button></div>`;
        return { onRealtime() {}, destroy() {} };
      }
      const visible = accounts.filter((a) => !(a.role === "social_worker" && (!a.assigned_participant_ids || a.assigned_participant_ids.length === 0)));
      let activeRole = "elder";

      const renderAccounts = () => {
        const list = visible.filter((a) => a.role === activeRole);
        const box = root.querySelector("#demo-account-list");
        if (!box) return;
        box.innerHTML = list
          .map((a) => {
            const pid = a.participant_id || (a.guardian_of && a.guardian_of[0]) || "";
            const initial = a.role === "social_worker" ? "복" : pid || "?";
            const sub = a.role === "social_worker" ? "A·B·C 담당" : a.role === "guardian" ? `${pid} 어르신 보호자` : `${pid} 어르신`;
            return `
              <button type="button" class="demo-account" data-account="${esc(a.id)}">
                <span class="avatar avatar-${esc(a.role)}">${esc(initial)}</span>
                <span class="demo-account-text"><strong>${esc(a.display_name)}</strong><span>${esc(sub)}</span></span>
                ${HY.icon("chevronRight", 18)}
              </button>`;
          })
          .join("");
        HY.qsa(".demo-account", box).forEach((btn) => {
          btn.addEventListener("click", () => login(btn, btn.dataset.account));
        });
      };

      const login = async (btn, accountId) => {
        await HY.withBusy(btn, async () => {
          try {
            const result = await HY.api("/api/login", { method: "POST", body: { account_id: accountId }, skipAuthRedirect: true });
            HY.state.account = result.account;
            HY.onLoggedIn(result.account);
          } catch (err) {
            HY.toast(err.message, "error");
          }
        });
      };

      root.innerHTML = `
        <div class="login-screen">
          <div class="login-box">
            <div class="login-brand">
              <span class="logo-mark">${HY.icon("logo", 36)}</span>
              <h1>효자신</h1>
              <p class="login-tagline">신기만 하면 안부를 챙기는 효자</p>
              <p class="login-intro">스마트 슬리퍼가 어르신의 걸음을 살펴요.<br />오늘의 안부를 가족과 복지사가 함께 확인해요.</p>
            </div>

            <div class="role-select" role="tablist" aria-label="역할 선택">
              ${ROLES.map(
                (r) => `<button type="button" role="tab" class="role-card ${r.key === activeRole ? "active" : ""}" data-role="${r.key}" aria-selected="${r.key === activeRole}">
                  <span class="role-card-ico">${HY.icon(r.icon, 24)}</span>
                  <span class="role-card-text"><strong>${esc(r.label)}</strong><span>${esc(r.desc)}</span></span>
                  <span class="role-card-check">${HY.icon("check", 14)}</span>
                </button>`
              ).join("")}
            </div>

            <div class="demo-box">
              <div class="demo-box-head">
                <span class="demo-box-title">시연 계정으로 체험하기</span>
                <span class="badge badge-demo">${esc(demo.label || "가상 시연")}</span>
              </div>
              <div class="demo-account-list" id="demo-account-list"></div>
            </div>

            <p class="login-foot">모든 인물·걸음 수·응답·복지정보는 가상 시연 자료예요.</p>
          </div>
        </div>`;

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

      return { onRealtime() {}, destroy() {} };
    },
  };
})();
