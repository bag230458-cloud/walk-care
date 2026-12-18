# P17. 새 디자인 1: 색, 글꼴, 시작 화면, 복지사 메뉴

팀원의 디자인 시안을 이미 만들어진 `web/`에 입힌다. 이 세션은 모두가 함께 쓰는 부분을 만든다. 끝나면 P18(보호자·어르신), P19(복지사), P20(케이스·시연 관리)이 이 위에서 동시에 일한다.

먼저 읽을 것: `docs/web-design.md` 전체, `docs/design/screens/Main.html`, `LoginGuardian.html`, `LoginAdmin.html`, `AdminHome.html`, 지금의 `web/src/styles/base.css`, `App.tsx`, `pages/Login.tsx`, `pages/worker/Layout.tsx`, `components/ui.tsx`.

수정 가능: `web/index.html`, `web/public/**`, `web/scripts/**`, `web/src/App.tsx`, `web/src/labels.ts`, `web/src/pages/Login.tsx`, `web/src/pages/worker/Layout.tsx`, `web/src/pages/worker/Trends.tsx`(빈 화면), `web/src/components/ui.tsx`, `web/src/components/Icon.tsx`(새로), `web/src/styles/base.css`, `login.css`, `nav.css`(새로), `worker.css`(메뉴 부분을 `nav.css`로 옮기는 것만), `web/src/main.tsx`, `web/src/pwa/**`

## 할 일

1. **`base.css`**: 색 변수, 글꼴, 버튼, 입력칸, 구역, 알약, 점수, 안내 띠, 칩(`.seg`), 막대를 `docs/web-design.md`대로 바꾼다. 예전 변수 이름도 새 값으로 이어 둔다. 이미 있는 클래스 이름은 유지한다.
   - `.section`은 PC에서 흰 카드이고 휴대폰에서는 여백으로 나눈 구역이다. `.cols` 안의 구역도 각각 카드다. 카드의 높이가 나란한 칸에서 맞는다. 카드 사이는 16px이다(`worker.css`에 이 간격을 0으로 만드는 예전 규칙이 있으면 지운다). PC의 `--soft` 바탕 위에 바로 놓이는 칩과 입력칸은 흰 바탕에 `--line` 테두리라서 보여야 한다. `range`, `checkbox`, `radio`에는 `accent-color: var(--brand)`를 준다.
   - 새 클래스: `.card`(흰 카드), `.card-soft`, `.card-alert`(`--high-bg`), `.card-brand`(`--brand-bg`), `.pick`(하나를 고르는 큰 버튼. `aria-pressed`나 안의 `input:checked`로 모양이 바뀐다), `.btn-soft`(보조 버튼), `.btn-big`(높이 58px), `.avatar`(`.avatar-high`, `.avatar-dashed`), `.enter`(자식이 순서대로 떠오름), `.live-dot`, `.draw`(선 그리기), `.grow`(막대 자라기). 맨 위 주석 표에 용도를 적는다. 다음 세션은 이 표만 보고 쓴다.
2. **글꼴**: `index.html`에서 IBM Plex 대신 Pretendard(jsDelivr `gh/orioncactus/pretendard@v1.3.9/dist/web/variable/pretendardvariable-dynamic-subset.min.css`)를 받는다. `theme-color`, 매니페스트 색, 아이콘을 새 청록으로 맞춘다. 아이콘은 시안 `Main`의 로고(청록 둥근 네모에 흰 발자국 둘)와 같은 모양이다. `scripts/make-icons.mjs`로 PNG도 다시 만든다.
3. **`Icon.tsx`**: 시안에 쓰인 선 아이콘을 `<Icon name="..." />` 하나로 모은다. 이름: `home`, `trend`, `case`, `map`, `heart`, `people`, `grid`, `clock`, `back`, `check`, `smile`, `service`, `logout`. `aria-hidden`이고 색은 `currentColor`다. 시안에 없는 `case`, `map`, `logout`은 같은 굵기로 그린다.
4. **시작 화면과 로그인**(`/login`): `docs/web-design.md`의 시작과 로그인.
   - 첫 화면의 역할 카드는 라디오처럼 하나만 고른다(처음에는 `보호자`). 설명은 어르신 `오늘 걸음을 보고 안부에 답해요`, 보호자 `안부 요청을 받고 답해요`, 복지사 `먼저 연락할 분을 확인해요`.
   - 주요 버튼을 누르면 `보호자 로그인` 양식이 나온다. 뒤로 가기로 돌아온다. 오류 문구와 저장 방식은 지금 그대로다. 다른 역할의 계정으로 로그인해도 막지 않고 그 계정의 화면으로 간다.
   - `예시 데이터로 바로 열기`의 다섯 버튼은 이름(`복지사 웹`, `보호자 앱`, `어르신 앱 · 어르신 B`, `어르신 앱 · 시연자`, `시연 관리`)을 그대로 두고 첫 화면 아래에 작은 칩으로 둔다. `VITE_USE_MOCK=0`인 빌드에는 들어가지 않는다.
   - PC에서는 `--soft` 바탕 가운데에 흰 카드로 놓는다. 예전 슬리퍼 그림은 지운다.
5. **복지사 메뉴**(`Layout.tsx`, `nav.css`): `docs/web-design.md`의 복지사 틀. 메뉴 이름은 `오늘`, `보행 추이`, `케이스`, `위험도 지도`. 주소는 `/worker/elders`, `/worker/trends`, `/worker/cases`, `/worker/map`. 휴대폰 아래 탭은 `env(safe-area-inset-bottom)`까지 바탕을 채운다. 휴대폰의 `로그아웃`은 P19가 `오늘` 화면에 넣을 수 있게 `<LogoutButton />`을 `Layout.tsx`에서 내보내고, 다른 화면에서는 보이지 않아도 된다.
6. **`/worker/trends`**: 경로를 만들고 `pages/worker/Trends.tsx`에 제목만 있는 화면을 둔다. P19가 채운다.
7. **`ui.tsx`**: `ScoreTag`, `ScoreParts`, 상태 알약, `TimelineBand`, 안내 띠를 새 모양으로. 내보내는 이름과 받는 값은 바꾸지 않는다. 더하는 것은 된다: `<Avatar alias level collection />`(`어르신 X`는 `X`, 그 밖에는 첫 글자. `시연자`는 `시`). `ScoreParts`는 항목마다 이름, 막대, `40 / 40`이 한 줄이고 근거 문장이 그 아래다. 배점의 절반을 넘으면 막대가 `--high-chart`, 아니면 `--brand`.

## 지킬 것

- 이 작업은 **모양을 바꾸는 일**이다. `web/src/api/**`, 화면의 동작, 다시 읽는 간격, 저장 순서, 문구는 바꾸지 않는다. 문구를 바꾸는 곳은 아래에 적힌 곳뿐이다. 버튼과 링크의 이름, `aria-*`를 지운 채로 두지 않는다.
- `docs/web-design.md`를 처음부터 끝까지 읽고 그대로 따른다. 모양이 헷갈리면 시안 HTML(`docs/design/screens/`)의 인라인 스타일 값을 그대로 쓴다. 시안의 사람 이름, 수치, 문구는 옮기지 않는다. 우리 화면의 사람은 `어르신 A` 같은 가명이다.
- 시안에만 있는 기능(긴급 도움 요청, 상태 버튼 6개, 숫자 6개 로그인, 회원가입, 서비스 신청, 알림 설정, 대상자 등록, 조회 이력, 연결 관리, 특보 띠, 전화 걸기)은 이 작업에서 만들지 않는다. `docs/web-design.md`에 있더라도 상태 버튼 6개, 긴급 도움 요청, 신청 요청, 동별 위험도 카드, 하중 비율, 가까운 기관은 P21~P24가 만든다. 눌러도 아무 일이 없는 버튼을 두지 않는다.
- 새 패키지를 넣지 않는다. 하위 에이전트를 띄우지 않는다. 커밋하지 않는다. 수정 가능 범위 밖의 파일을 바꿔야 하면 바꾸지 말고 보고에 적는다.
- 화면에 들어올 때의 움직임은 처음 한 번만이다. 몇 초마다 다시 읽을 때 `key`가 바뀌어 다시 움직이면 안 된다.
- 360px, 390px, 768px, 1280px, 1440px에서 옆으로 넘치지 않는다. `.sr`은 표에 직접 붙이지 않는다.

## 확인과 보고

`npm run build`와 `npm test`가 통과해야 한다. 같은 오류를 두 번 고쳐도 안 되면 멈추고 알린다. 바꾼 파일과 내용을 짧게, 명령의 실제 출력 끝부분, 확인하지 못한 것을 보고한다.
