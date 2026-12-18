# P14. 화면 기초: 프로젝트, 예시 데이터, 로그인, 설치

## 1. 너의 역할과 이번 작업

너는 React와 TypeScript에 익숙한 프런트엔드 개발자다. `web/` 폴더를 처음부터 만든다. 이 작업이 끝나면 다른 세션 세 개가 동시에 화면을 하나씩 채운다. 그래서 **함께 쓰는 것을 이번에 모두 끝내야 한다.**

1. Vite + React + TypeScript 프로젝트
2. API 타입과 호출 함수
3. 서버 없이 전체 시연 흐름이 도는 예시 데이터
4. 디자인 기준 CSS, 문구, 공용 컴포넌트
5. 역할별 주소, 로그인 화면, 로그인 유지
6. 홈 화면 설치(PWA)

보호자, 어르신, 복지사, 관리 화면의 내용은 만들지 않는다. 자리만 둔다.

## 2. 먼저 읽을 파일

순서대로 끝까지 읽는다.

1. `docs/web-mock-data.md`: 예시 데이터와 규칙. **이번 작업의 핵심 기준**
2. `docs/web-design.md`: 색, 글자, 배치
3. `docs/api-db-spec.md`의 처음부터 "공공데이터·AI 에이전트 API"의 `POST /agent/ask`까지 (DB 스키마는 읽지 않아도 된다)
4. `docs/service-matching.md`
5. `docs/features/README.md`의 "모든 화면에 적용하는 규칙", `docs/features/01-common.md`의 A1~A3

문서끼리 다르면 `docs/api-db-spec.md`, `docs/web-mock-data.md`, `docs/features/` 순서로 따르고, 다른 곳을 보고한다. `docs/tasks/`는 읽지 않는다. 저장소 루트의 PDF와 HWP 파일은 열지 않는다.

## 3. 만들 파일

`web/**` 전부와, 없을 때만 `data/service-matching.json`, `data/public-samples.json`. 다른 파일은 고치지 않는다. `web/` 폴더가 이미 있으면 덮어쓰지 말고 멈춘 뒤 알린다.

```
web/
  package.json  tsconfig.json  vite.config.ts  index.html  .env.example  .gitignore
  public/       icon.svg  icon-192.png  icon-512.png  apple-touch-icon.png  manifest.webmanifest  sw.js
  scripts/      make-icons.mjs
  test/         mock.test.ts
  src/
    main.tsx  App.tsx  labels.ts
    api/        types.ts  client.ts  mock.ts  matching.ts  clock.ts
    pwa/        register.ts  InstallGuide.tsx
    components/ ui.tsx
    styles/     base.css  login.css  family.css  worker.css  case.css  admin.css
    pages/
      Login.tsx
      family/   GuardianApp.tsx  ElderApp.tsx
      worker/   Layout.tsx  Elders.tsx  ElderDetail.tsx  RiskMap.tsx
      cases/    Cases.tsx
      admin/    Admin.tsx
```

`family.css`, `worker.css`, `case.css`, `admin.css`는 첫 줄에 어느 화면용인지 주석만 적어 둔다. 자리만 두는 화면은 제목 한 줄을 보여 준다.

## 4. 프로젝트

- 의존성은 아래뿐이다. 다른 패키지를 넣지 않는다.

```json
"dependencies": { "react": "^19.3.1", "react-dom": "^19.3.1", "react-router-dom": "^7.18.8" },
"devDependencies": { "@types/node": "^22.0.0", "@types/react": "^19.3.4", "@types/react-dom": "^19.3.0",
  "@vitejs/plugin-react": "^6.3.1", "typescript": "^7.1.2", "vite": "^8.4.4" }
```

- 명령: `dev`는 `vite`, `build`는 `tsc --noEmit && vite build`, `preview`는 `vite preview`, `test`는 `vite build --ssr test/mock.test.ts --outDir .test-build --emptyOutDir --logLevel warn && node .test-build/mock.test.js`.
- 배포판(Ubuntu 등)의 Node는 TypeScript를 바로 읽지 못하므로 시험 파일을 Vite로 묶은 뒤 돌린다. 시험 안에서 `node:test`를 쓴다. 시험이 읽는 `docs/`와 `data/`의 위치는 `process.cwd()`(`web/`)를 기준으로 정한다. 시험용 묶음에는 `public/`을 복사하지 않는다. `.test-build/`는 `.gitignore`에 넣는다.
- `src/api/`의 `mock.ts`, `matching.ts`, `clock.ts`, `types.ts`는 `import.meta.env`와 React를 쓰지 않는다. `tsconfig.json`에 `resolveJsonModule`, `verbatimModuleSyntax`, `strict`, `noUnusedLocals`를 켠다.
- `vite.config.ts`: `/api`를 `http://localhost:8000`으로 넘기고, `server.fs.allow`는 `['.', '../data']`. 저장소 전체를 열지 않는다.
- `.env.example`: `VITE_USE_MOCK=1`. 값이 `0`일 때만 서버를 부른다. 값이 없으면 예시 데이터다.

## 5. API 층

### 5-1. `types.ts`

`docs/api-db-spec.md`의 화면용 응답을 모두 타입으로 쓴다. 필드 이름을 바꾸거나 더하지 않는다. `null`이 올 수 있는 값은 `| null`로 쓴다. 다른 세션이 이 이름을 그대로 쓴다.

`Role, Level, Trend, Source, CollectionStatus, CaseStatus, Trigger, EscalateReason, CheckinAnswer, CheckinResult, Decision, Outcome, LinkStatus, Fact, Facts, NeedType, Activity, Items<T>, Session, Me, Collection, ElderItem, ElderDetail, VirtualService, DailyMetric, DailyMetrics, HourlyMetric, Score, ScoreComponent, Live, LiveFoot, Deviation, DeviationFeature, Heatmap, DongRisk, CaseReason, CaseItem, CaseDetail, Checkin, CheckinList, LastCheckin, Consult, ConsultInput, ServiceLink, ServiceLinkInput, AgentRun, Classification, Signal, Recommendation, FamilyElder, Today, TimelineState`

- `Source`는 `slipper | replay | virtual`. `CollectionStatus`는 `ok | stale | virtual | none | withdrawn`.
- `CaseItem.trigger`는 `sudden_drop | gradual_decline | threshold | posture | edge_alert | manual`.
- 명세에 이름만 있고 형식이 흩어져 있는 것: `Me = {user_id, role, elders: [{id, alias}]}`, `Consult`는 명세의 `GET /cases/{id}`에 적힌 `consults` 형식, `Checkin`에는 복지사만 받는 `requested_by`와 `late_*`를 더한 `CaseCheckin`을 따로 둔다. `PATCH /cases/{id}`의 응답은 `CaseDetail`, 상담 저장은 `Consult`, `PATCH /service-links/{id}`는 `ServiceLink`다.
- `Deviation.reason`은 `few_steps | no_signal | null`.
- `Classification`의 `type`, `measured`, `direction`은 `null`일 수 있다. `agrees`도 측정 결과를 모르면 `null`이다.

### 5-2. `client.ts`

- `USE_MOCK`, `api.get/post/patch`, `ApiError(code, message)`, `session`, `useApi`.
- 오류 응답 `{"error": {"code", "message"}}`를 `ApiError`로 바꾼다. 응답을 못 받으면 `서버에 연결하지 못했습니다`.
- `UNAUTHORIZED`를 받으면(로그인 요청 자체는 빼고) 저장한 로그인을 지우고 로그인 화면으로 보낸다.
- `useApi<T>(path, pollMs = 0)` → `{data, error, reload}`.
  - `path`가 `null`이면 부르지 않는다. 경로가 바뀌면 예전 경로의 값을 보여 주지 않는다.
  - 다시 읽다 실패하면 보고 있던 `data`를 남기고 `error`를 함께 준다. 다음에 성공하면 `error`를 지운다.
  - 탭이 가려지면(`document.hidden`) 되풀이를 멈추고, 다시 보이면 바로 한 번 읽는다.
  - 앞 요청이 끝나기 전에 다음 것을 겹쳐 보내지 않는다. 늦게 온 옛 응답이 새 값을 덮지 않는다.
  - 값이 그대로면 화면을 다시 그리지 않는다(JSON 글로 견준다). 읽을 때마다 입력칸이나 그래프가 새로 만들어지면 안 된다.

### 5-3. 로그인 유지

`session`은 다음과 같이 움직인다.

- 지금 탭의 로그인은 항상 `sessionStorage`(`gait-session`)에 둔다. 그래서 한 브라우저의 탭마다 다른 역할로 열 수 있다.
- 보호자와 어르신만 `localStorage`에도 역할별로(`gait-session-guardian`, `gait-session-elder`) 남긴다. 복지사와 관리자는 남기지 않는다.
- 탭에 로그인이 없으면 주소로 찾는다. `/guardian`이면 보호자 것, `/elder`면 어르신 것을 되살린다. `/`이면 남은 것이 하나일 때만 되살리고, 둘이면 로그인 화면을 보여 준다.
- 로그아웃하면 이 탭의 것과 그 역할의 `localStorage` 것을 함께 지운다.
- 저장된 글이 깨져 있으면 로그인하지 않은 것으로 본다. 화면이 멈추면 안 된다.

### 5-4. `clock.ts`, `matching.ts`, `mock.ts`

`docs/web-mock-data.md`를 그대로 구현한다. 숫자와 문구를 새로 지어내지 않는다.

- `clock.ts`: `clock.now()`(밀리초)와 시험에서 시각을 바꾸는 함수. 시각을 KST 글자(`2026-12-19T03:12:00+09:00`)로 바꾸는 함수와 'n일 전' 날짜 함수도 여기 둔다. 컴퓨터의 시간대와 관계없이 KST로 나와야 한다.
- `matching.ts`: `classify(...)`와 `match(...)`는 저장소나 시각을 읽지 않는 순수 함수다. 규칙 파일의 값으로만 정하고 코드에 서비스 ID를 쓰지 않는다. 서버가 파이썬으로 같은 규칙을 만들므로 규칙마다 짧은 주석을 단다.
- `mock.ts`: `mockRequest(method, path, body, session): Promise<unknown>`. 9장 표의 경로를 모두 처리한다. 저장소는 `localStorage`를 쓴다. 역할과 연결된 대상자를 확인한다.
- **바뀐 것이 있을 때만 저장하고 `navigator.locks`로 감싼다**(`docs/web-mock-data.md` 1장). 읽을 때마다 저장하면 탭이 여러 개일 때 방금 저장한 것이 사라진다.
- `mock.ts`의 오류는 `ApiError`를 던진다. `client.ts`가 `import.meta.env`를 쓰므로 `ApiError`는 `types.ts`에 둔다.

## 6. 문구와 공용 컴포넌트

### 6-1. `labels.ts`

여러 화면이 함께 쓰는 문구다. 한 화면에서만 쓰는 문구는 그 화면 파일에 둔다.

| 이름 | 값 |
| --- | --- |
| `LEVEL` | 높음, 주의, 낮음 |
| `TREND` | 급락, 점진 하락, 변화 없음, 기준선 형성 중 |
| `TRIGGER` | 보행 급락, 보행 점진 하락, 점수 기준 초과, 자세 이상 신호, 무동작 신호, 직접 등록 |
| `STATUS` | 발굴 후보, 안부 확인 중, 복지사 확인 필요, 상담 중, 종결 |
| `ANSWER` | 괜찮으세요, 도움이 필요해요, 연락이 안 돼요, 마감까지 응답 없음, 요청 취소됨 |
| `DECISION` | 서비스 연계, 관찰 유지, 오탐, 필요 없음 |
| `OUTCOME` | 연계 완료, 안정 확인, 본인 거절 |
| `LINK` | 제안함, 신청함, 이용 시작, 이용 안 함 |
| `SOURCE` | 슬리퍼 실측, 공개 데이터 재생, 시연용 가상 기록 |
| `COLLECTION` | 수신 중, 수신 끊김, 시연용 가상 기록, 기기 없음, 동의 철회 |
| `ACTIVITY` | 평소와 비슷함, 평소보다 줄어듦, 평소 활동을 파악하는 중, 최근 기록 없음 |
| `USAGE` | 이용 중, 종료, 이용 여부 확인 필요 |
| `COMPONENT` | 활동 변화, 보행 안정성, 복지 공백, 한파·폭염 |

함수: `num(값, 단위)`(`null`이면 `미확인`), `time(iso)`(`03:14`), `day(iso)`(`12월 19일`), `ago(iso)`(`방금`, `12분 전`, `3시간 전`, `2일 전`), `seconds(ms)`(1000 이상이면 `1.64초`, 아니면 `690ms`). 시각은 **글자에서 잘라** 쓰고 컴퓨터 시간대로 바꾸지 않는다.

### 6-2. `components/ui.tsx`

| 이름 | 하는 일 |
| --- | --- |
| `hasScore(collection)` | 수신 상태가 `ok`나 `virtual`이면 참. **점수를 보여 줄지 정하는 곳은 모두 이 함수를 쓴다** |
| `ScoreTag({score, level, collection})` | 점수. `hasScore`가 거짓이면 `수집 상태 확인 필요`(`withdrawn`은 `동의 철회`), 점수가 없으면 `기준선 형성 중` |
| `StatusTag({status})` | 케이스 상태 |
| `ScoreParts({score})` | 네 항목의 점수, 막대, 근거 문장 |
| `Support({list})` | 이용 중인 지원 목록. 비었으면 `등록된 이력이 없습니다. 상담에서 이용 여부를 확인하세요.` |
| `Loading`, `Failed({message, retry})` | 불러오는 중, 실패와 `다시 불러오기` |
| `Stale({show})` | 다시 읽다 실패했을 때의 작은 글 `연결을 다시 확인하고 있습니다` |
| `useCountdown(deadlineAt)` | 남은 초(0 아래로 내려가지 않음). 0이 되면 멈춘다 |
| `remain(초)` | 1분보다 짧으면 `27초`, 길면 `1분 05초` |
| `TimelineBand({elderId})` | 아래 |

`TimelineBand`: `GET /demo/timeline`을 2초마다 읽어, 이 대상자의 하루 압축이 진행 중이거나 공개가 끝났을 때만 `가상 일별 기록 · 1일 = 5초 · 12월 17일 (2일 중 1일)`을 보여 준다. 아직 첫날이 열리지 않았으면 `가상 일별 기록 · 1일 = 5초 · 곧 시작합니다`. 닫기 버튼을 두지 않는다.

### 6-3. CSS

`base.css`에 `docs/web-design.md`의 색 변수, 기본 글자, 버튼, 입력칸, 표, 구역(`.section`, `.section-head`), 알약(`.tag`), 점수(`.score`), 안내 띠(`.notice`), 버튼 묶음(`.seg`), 본문 두 칸(`.cols`), 화면 낭독기 전용 글(`.sr`)을 둔다. 다른 세션은 `base.css`를 고치지 않고 자기 CSS 파일만 쓴다. 쓸 수 있는 클래스와 용도를 `base.css` 맨 위에 주석 표로 적는다.

- 예시 데이터 띠의 높이를 CSS 변수로 둔다. 띠가 없으면 0이다. 고정된 메뉴가 이 값만큼 아래에서 시작해야 맨 아래 버튼이 잘리지 않는다. 변수 이름은 `--band-h`로 하고 다른 세션도 쓴다. 화면 전체 높이는 `100vh`가 아니라 `calc(100vh - var(--band-h, 0px))`로 잡는다.
- 경로(`pathname`)가 바뀌면 맨 위로 올린다. 그러지 않으면 로그인 화면에서 내린 만큼 내려간 채로 다음 화면이 열린다.
- `TimelineBand` 아래에는 16px을 둔다. `summary`에는 펼칠 수 있다는 삼각형이 보인다.
- `.sr`은 표에 직접 붙이지 않는다. 감싼 `div`에 붙인다.

화면별 CSS는 화면의 맨 바깥 클래스(`.family`, `.worker`, `.case`, `.admin`) 안에서만 적용되게 쓴다. CSS 파일은 모두 `main.tsx`에서 가져온다.

## 7. 주소와 로그인

| 주소 | 역할 | 화면 |
| --- | --- | --- |
| `/login` | 누구나 | 로그인 |
| `/guardian`, `/elder`, `/admin` | 각 역할 | 자리 |
| `/worker` → `/worker/elders` | 복지사 | `Layout` 안에 목록 |
| `/worker/elders/:id`, `/worker/cases`, `/worker/cases/:id`, `/worker/map` | 복지사 | `Layout` 안에 각 화면 |
| `/`와 없는 주소 | | 자기 역할의 첫 화면. 로그인하지 않았으면 `/login` |

- 다른 역할의 주소를 열면 자기 화면으로 돌려보낸다. 로그인했어도 `/login`은 열린다. 직원이 휴대폰을 다른 계정으로 바꿀 때 쓴다.
- 로그인 화면은 `docs/web-design.md` 5장을 따른다. 왼쪽 그림은 SVG로 그리고, 슬리퍼 여섯 켤레가 잘리거나 글과 겹치지 않게 한다. 왼쪽 칸은 화면 높이에 고정해서(`sticky`) 1440×900과 1280×720에서 그림, 제목, 설명이 모두 처음 화면 안에 보이게 한다. 틀리면 `아이디나 비밀번호가 맞지 않습니다`만 보여 주고 아이디는 남긴다. 보내는 중에는 버튼을 막는다.
- 예시 데이터 모드에서만 바로 열기 버튼 다섯 개를 보여 준다(`docs/web-mock-data.md` 2장). `VITE_USE_MOCK=0`으로 빌드하면 버튼이 없어야 한다.
- 예시 데이터로 도는 동안 모든 화면 맨 위에 한 줄로 `예시 데이터로 표시 중입니다. 모두 가상 대상자이며 실제 측정값이 아닙니다.`를 보여 준다. 보호자와 어르신 화면에서는 `예시 화면`이라고 짧게 쓴다.

## 8. 홈 화면 설치

- `manifest.webmanifest`: 이름 `걸음으로 잇는 돌봄`, 짧은 이름 `걸음돌봄`, `start_url: "/"`, `scope: "/"`, `display: "standalone"`, 바탕 `#ffffff`, 테마 `#1c2a7a`, 언어 `ko`. 아이콘은 PNG 192·512(`any`)와 512(`maskable`). `index.html`에 `apple-touch-icon` 180px, 테마색, 글꼴을 넣는다.
- `icon.svg`는 아래를 그대로 쓴다.

```svg
<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64"><rect width="64" height="64" rx="14" fill="#1c2a7a"/><path d="M21 12c7 0 10 6 9 15-.6 6-2 8-2 13 0 6-2 11-7 11s-8-5-7-12c.6-4-1-8-1-14 0-8 3-13 8-13Z" fill="#fff"/><path d="M44 16c5 0 8 5 8 13 0 6-1.6 10-1 14 1 7-2 11-7 11s-7-5-7-11c0-5-1.4-7-2-12-1-9 2-15 9-15Z" fill="#ffb27a"/></svg>
```

- PNG는 `scripts/make-icons.mjs`로 만든다. 패키지 없이 Node 기본 기능(`node:zlib`)만 쓴다: 위 곡선을 짧은 선분으로 나눠 안팎을 판정하고 4×4로 나눠 가장자리를 부드럽게 한 뒤 PNG로 적는다. 바탕은 모서리까지 꽉 채운다(iPhone과 `maskable`은 기기가 모서리를 깎는다). 만든 PNG를 저장소에 함께 둔다. 만든 뒤 이미지를 열어 슬리퍼 두 짝이 보이는지 확인한다.
- `sw.js`: 화면 파일만 저장한다. **`/api/`로 가는 요청은 건드리지 않고 저장하지 않는다.** 화면 주소(`navigate`)는 인터넷에서 먼저 받고, 안 되면 저장한 `index.html`을 준다. `/assets/`처럼 이름에 해시가 있는 파일은 저장한 것을 먼저 쓴다. 새 버전이 설치되면 옛 저장분을 지우고 바로 쓴다. 배포본에서만 등록한다(`import.meta.env.PROD`).
- 인터넷이 끊기면 화면 위에 `인터넷 연결을 확인해 주세요`를 보여 주고, 이어지면 없앤다. 예시 데이터 모드에서는 보여 주지 않는다.
- `InstallGuide`: 보호자와 어르신 화면이 가져다 쓴다.

| 상황 | 보여 줄 것 |
| --- | --- |
| 이미 설치한 앱으로 열었음 | 아무것도 없음 |
| Android Chrome에서 `beforeinstallprompt`를 받음 | `홈 화면에 추가하면 바로 열 수 있어요`와 `앱 설치` 버튼 |
| iPhone·iPad | `공유 버튼을 누르고 '홈 화면에 추가'를 고르세요` |
| 그 밖 (PC 등) | 아무것도 없음 |

`닫기`를 누르면 그 기기에서 다시 보여 주지 않는다. `beforeinstallprompt`는 화면이 그려지기 전에 올 수 있으므로 `register.ts`에서 먼저 받아 둔다.

## 9. 시험 (`web/test/mock.test.ts`)

`localStorage`를 흉내 낸 것을 넣고 `clock`으로 시간을 옮긴다. 실제로 기다리지 않는다(`/agent/ask`의 0.9초는 시험에서 0으로 바꿀 수 있게 한다).

1. 처음 목록의 순서와 점수가 `docs/web-mock-data.md` 3장과 같다. 항목 점수의 합이 전체 점수와 같다.
2. 하루 압축: 시작 5초 뒤 하루가 열리고 케이스가 없다. 10초 뒤 B가 76점, `checking`, `guardian1`에게 요청 1개. 여러 번 읽어도 요청이 하나다.
3. 그 뒤 30초가 지나면 `escalated`, `no_answer`이고 `escalated_at`이 마감 시각과 같다. `GET /checkins`의 `last`에 남고 `can_answer_late`가 참이다.
4. 늦은 답은 `late`로 저장되고 케이스 상태가 그대로다. 두 번째는 `CONFLICT`.
5. 마감 전 `needs_help`는 바로 `escalated`. `ok`는 `checking` 그대로.
6. 어르신 A, B, D의 추천이 10장의 "확인용 정답"과 같다. 장기요양등급을 `yes`로 바꾼 결과도 같다.
7. C는 `blocked: "no_signal"`, G는 `few_days`이고 추천이 0개다(`classify`를 직접 부른다).
8. 상담 저장 → 연계가 생김 → `proposed → applied → linked` → `outcome`으로 종결. `proposed → linked`는 `CONFLICT`, 종결한 뒤의 변경은 모두 `CONFLICT`.
9. 종결하면 `GET /elders`의 `open_case_id`가 `null`이 된다.
10. 보호자가 `GET /elders`를 부르면 `FORBIDDEN`. `/me/elders` 응답 글에 `steps`와 `score`가 없다.
11. 초기화를 두 번 해도 결과가 같다.
12. 컴퓨터 시간대를 `TZ=America/New_York`으로 바꿔 돌려도 모두 통과한다.
13. 처음 만든 뒤 읽기 요청을 여러 번 해도 `localStorage.setItem`이 불리지 않는다. 시간에 따라 바뀔 때만 불린다.
14. `data/`의 두 파일이 `docs/web-mock-data.md` 11장의 내용과 같다.

## 10. 확인

```bash
cd web && npm install && npm run build && npm test && TZ=America/New_York npm test
VITE_USE_MOCK=0 npx vite build --outDir /tmp/gait-nomock && ! grep -rq "예시 데이터로 바로 열기" /tmp/gait-nomock
```

모두 통과해야 한다. 브라우저를 쓸 수 있으면 로그인 화면과 다섯 버튼을 눌러 본다. 1440×900과 390×844에서 본다. 쓸 수 없으면 "화면 확인 안 함"이라고 적는다.

## 11. 지킬 것과 하지 말 것

- 파일마다 하는 일이 하나이고 짧게 쓴다. 쓰지 않는 기능을 미리 만들지 않는다. 주석은 이유가 필요한 곳에만 한국어로 쓴다.
- 화면에 '낙상', '넘어짐 감지', '응급', '위험군', '진단합니다'를 쓰지 않는다. 추천 방향의 `건강 확인과 넘어짐 예방`과 서비스 이름은 그대로 둔다.
- 실명, 연락처, 인증키를 넣지 않는다.
- 상태 관리 라이브러리, CSS 도구, 시험 도구를 더하지 않는다.
- 알림 목록, 푸시, 특보 배너, 추가 질문, 재연락 모아보기, 동의 관리, 공개 데이터 재생은 이번 범위가 아니다.
- 커밋하지 않는다. 하위 에이전트를 띄우지 않는다. 같은 오류를 두 번 고쳐도 안 되면 멈추고 알린다.

## 12. 끝나면 보고할 것

1. `npm run build`와 `npm test`의 실제 출력 끝부분
2. 다른 세션이 쓸 것: `useApi`, `ui.tsx`, `labels.ts`, `base.css` 클래스의 사용법을 짧게
3. 문서와 다르게 한 것, 문서끼리 어긋난 것, 모호해서 스스로 정한 것
4. 확인하지 못한 것
