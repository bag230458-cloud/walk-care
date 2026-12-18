# 12. 어르신·보호자 앱

> **화면은 빈 `web/`에서 처음부터 만든다(12-18 결정).** 로그인 유지와 설치는 [P14](../prompts/P14-web-base.md), 두 화면은 [P10](../prompts/P10-web-family.md)으로 만든다. 이 문서는 그 뒤에 서버 연결과 푸시를 붙일 때 쓴다.

- **목표**: 휴대폰에 설치해 쓰는 어르신·보호자 앱을 완성한다.
- **먼저 끝나야 할 작업**: 07, 08, 10, 11-1
- **모델**: DeepSeek V4.1 Flash 1214
- **읽을 문서**
  - `docs/features/08-guardian-app.md`, `docs/features/09-elder-app.md`
  - `docs/features/01-common.md`의 A2, A3, A5
  - `docs/features/README.md`의 "모든 화면에 적용하는 규칙"
- **수정 가능**: `web/src/pages/ElderApp.tsx`, `web/src/pages/GuardianApp.tsx`, `web/src/pages/Login.tsx`, `web/src/api/client.ts`, `web/src/pwa/**`, `web/src/main.tsx`, `web/src/styles.css`, `web/public/**`, `web/index.html`

## 만들 것

1. 로그인 유지: 보호자·어르신은 `localStorage`, 복지사·관리자는 `sessionStorage`. 한 브라우저의 탭 3개에서 세 역할을 동시에 열 수 있어야 한다.
2. 홈 화면 설치: PNG 아이콘, 서비스 워커, Android와 iPhone 설치 안내.
3. 푸시: '알림 받기' 버튼, 구독, 알림을 눌렀을 때 화면 열기, 로그아웃할 때 구독 해제.
4. 보호자: 요청 이유별 문구, 남은 초, 넘어간 결과와 늦은 답(H6), 마지막 기록 시각(H5).
5. 어르신: 평소에는 오늘 걸음만, 요청이 오면 안부 응답만, 슬리퍼는 끊겼을 때만. 로그아웃 버튼을 뺀다.
6. 마감된 뒤의 안내 문구, 메모 200자 제한, 배터리 안내 문구.

서비스 워커는 화면 파일만 저장한다. `/api/` 응답은 절대 저장하지 않는다.

## 하지 않을 것

어르신 앱에 네 번째 기능 추가, 점수나 위치 표시.

## 확인

```bash
cd web && npm run build
```

설치와 푸시는 HTTPS로 배포한 뒤 실제 휴대폰에서 사람이 확인한다.

- [ ] 앱을 완전히 닫았다 열어도 로그인이 유지된다.
- [ ] Android와 iPhone에서 홈 화면에 추가하면 주소창 없이 열린다.
- [ ] 앱을 닫은 휴대폰에서 안부 요청 알림을 받는다.
- [ ] 새로 배포한 뒤 다시 열면 새 화면이 나온다.
- [ ] 오늘 걸음이 없으면 0이 아니라 "아직 기록이 없어요"가 나온다.
