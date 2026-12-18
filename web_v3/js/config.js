/* 효자신 v3 연동 웹 — 로컬 시연 설정 (외부 배포·실제 자격증명 아님) */
(function () {
  "use strict";
  window.HY_V3_CONFIG = {
    apiBase: "/api/v1",
    exampleMode: false,
    // 시연 계정 비밀번호는 소스에 넣지 않는다. 로컬 시연 로그인은 v3_web_server.py가 env의 DEMO_PASSWORD로 처리한다.
    demoAccounts: [
      { role: "elder", username: "elder2", label: "어르신 B", desc: "어르신 B (가상) · 오늘 걸음·슬리퍼 상태" },
      { role: "elder", username: "elder1", label: "시연자", desc: "시연자 · 실제 슬리퍼 계정 (현재 미수신)" },
      { role: "guardian", username: "guardian1", label: "보호자 1", desc: "어르신 B·시연자 보호자 · 승인 서비스·신청 도움 요청" },
      { role: "guardian", username: "guardian2", label: "보호자 2", desc: "어르신 A 보호자" },
      { role: "guardian", username: "guardian3", label: "보호자 3", desc: "어르신 C·E·F·G 보호자" },
      { role: "worker", username: "worker1", label: "담당 복지사", desc: "어르신 A~H·시연자 담당 · AI 추천 검토·승인" },
      { role: "admin", username: "admin1", label: "시연 관리자", desc: "시연 초기화·기기 관리 (대상자 조회만 우선 연동)" },
    ],
  };
})();
