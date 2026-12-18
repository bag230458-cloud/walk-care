# 걸음으로 잇는 돌봄 — 새 웹 프론트엔드 (`web/`)

기존 `static/` 프론트엔드, `app/` 백엔드, `ml/` 모델, 발표용 DB를 수정하지 않고
**`web/`에 독립 구현한 실제 동작 웹 서비스**입니다. 기존 API·세션·권한·ML 런타임을
`web/serve.py` 래퍼로 그대로 사용합니다.

## 실행

```bash
# 새 웹 서빙: --db 경로에 기존 발표 DB가 있으면 그대로 읽고, 없으면 새 가상 DB를 만든다.
.venv/bin/python web/serve.py --host 0.0.0.0 --port 8000 --db data/presentation.db

# 안전한 시연: 임시 DB로 실행 (현재 저장소에는 data/presentation.db 파일이 없으므로 새 DB가 생성된다)
.venv/bin/python web/serve.py --host 127.0.0.1 --port 8000 --db /tmp/walkcare_web_demo.db
```

- 브라우저: `http://127.0.0.1:8000/` (해시 라우팅: `#/dashboard`, `#/elder`, `#/guardian`, `#/live`, `#/participants/B/consult` 등)
- 기존 서버(`.venv/bin/python -m app.server`)와 기존 `static/`은 그대로 남아 있습니다.
- 시연 계정: `sw_kim`(복지사), `elder_b`/`guardian_b`(B), `elder_a`/`guardian_a`(낙상 A), `sw_other`(권한 시험). 모든 계정은 가상입니다.
- 선택 환경변수: `WALKCARE_FALL_ELDER_TIMEOUT_SEC`(기본 15초), `WALKCARE_FALL_GUARDIAN_TIMEOUT_SEC`(기본 20초), `WALKCARE_DEVICE_TOKEN`(센서 API용). 타이머는 시연용입니다.

## 화면

| 경로 | 역할 | 내용 |
|---|---|---|
| `#/` | 공통 | 랜딩·서비스 설명·가상 고지·역할별 시연 계정 8개 로그인 |
| `#/dashboard` | 복지사 | 총 참여자/안부 확인/보호자 응답 대기/기기 확인/긴급 도움, 가상 낙상 시연 제어, 같은 걸음·다른 기준선 비교, 점수 대신 근거, 검색/필터/정렬 우선순위 목록 |
| `#/participants/:id` | 복지사·본인·공유 보호자 | 요약: 오늘 걸음·기준선·감소율·7/28일 추세·30일 기준선 그래프·규칙 기반 자연어 설명 |
| `#/participants/:id/analysis` | 동일 | Modified Z·CUSUM 추이, 급격/점진/혼합 패턴, 시간대별 걸음(자료 있을 때만), 보행 안정성·비대칭·뒤꿈치→발볼, 기준선 지표 11종, 관측 품질·결측·기기 확인, 활동 신호/기기 이력 |
| `#/participants/:id/consult` | 복지사 | 보호자 응답 확인 → 상담 저장(내용·원하는 지원·이용 여부·재연락일) → 복지서비스 조회·선택·근거 연결 → 재연락 예정 등록 → 저장/진행/보호자 응답 이력 |
| `#/live` · `#/live/:id` | 복지사 | 1초 polling 실시간 스냅샷, SIMUL 공개 데이터 재생 시작/일시정지/재개/종료, 뒤꿈치·발볼 4지점 압력 추이·발 도식(두 지점만), IMU 6축 크기(가속도·각속도) 그래프, 상태·모델 4종 비교·합의·규칙 비교, 입력 창·보류·보정·처리 품질, 보행 특징 |
| `#/elder` | 어르신 | 큰 글씨 오늘 상태(실시간 상태와 일별 기록 구분), 걸음·기준선·비교·관측 품질·슬리퍼 연결·마지막 측정, 낙상 시연 큰 응답 버튼, 안부 응답(괜찮아요/도움 필요/복지사에게 도움 요청)과 초안 보존 |
| `#/guardian` | 보호자 | 공유 동의된 요약, 실시간 슬리퍼 상태(세션 없음 vs 연결 끊김 vs 측정 중 구분), 달라진 점 알림, 보호자 확인 요청·응답(괜찮음/확인 요청/공유 중단), 낙상 확인 타이머·응답, 복지사 확인·인계 단계, 내 응답 이력 |

## 구조

```
web/
  index.html            # /static/styles.css, /static/js/app.js 참조
  styles.css            # 기존 디자인 토큰을 확장한 반응형 스타일
  favicon.svg
  serve.py              # app.server.STATIC_DIR=web + API 직렬화 래퍼
  js/
    app.js              # 해시 라우터, 상태, API, 화면 렌더, 1초 polling, 액션
    charts.js           # 외부 라이브러리 없는 SVG 선/막대/발 도식/확률 바
    icons.js            # 인라인 SVG 아이콘
  verify_web.py         # 실제 Chromium 통합 검증 (임시 DB·임시 서버)
  verification_report.json
  screenshots/          # 23개 검증 스크린샷
  README.md / REPORT.md / BUILD_LOG.md
```

- 외부 CDN·프런트 빌드 도구·외부 API 호출 없음. vanilla ES module + 기존 표준 HTTP 서버.
- 라우팅은 해시 기반이라 정적 서버에서 새로고침이 깨지지 않습니다.
- 실시간 영역은 DOM 컨테이너 단위로만 갱신하며, 입력 중인 상담·응답 초안은 `state.drafts`에 보존됩니다. 낙상 배너는 이벤트 서명이 바뀔 때만 다시 그리고 남은 시간만 갱신해 입력 포커스를 유지합니다.
- 출처를 항상 구분합니다: `virtual_demo_30d`, `sensor_simulator`, `arduino_realtime`, `simul_public_replay`. 공개 재생은 IMU 전용이라 압력·걸음·규칙 비교를 `미측정`으로 표시합니다.
- 압력 도식은 실제 부착된 **뒤꿈치·발볼 두 지점**만 표현하며 발바닥 전체 압력 분포를 생성하지 않습니다. 점수는 백엔드 `score_rubric`이 합산 보류면 그대로 보류로 표시합니다.

## `serve.py` 래퍼에 대한 중요 메모

로컬 검증 중 **여러 역할이 동시에 1초 polling하고 낙상 이벤트를 트리거하면** 기존 SQLite 연결이 동시에 열고 닫히며 WAL 전환 락에서 대기하는 현상이 관찰되었습니다(서버 요청 로그 정지, 스택 샘플에서 다수 스레드가 `sqlite3WalClose`/`findReusableFd` 락 대기). 기존 `app/` 코드는 수정하지 않았고, 새 래퍼 `web/serve.py`에서 API 라우트 처리에 프로세스 내 `RLock`을 걸어 SQLite 연결 수명주기를 직렬화했습니다. 정적 파일은 락 없이 서빙됩니다. 기존 `app.server`를 직접 실행하는 경로는 변경되지 않았습니다.

## 검증

```bash
.venv/bin/python web/verify_web.py       # 임시 DB + 임시 서버 + Playwright Chromium
.venv/bin/python -m pytest -q            # 기존 백엔드 회귀 테스트: 142 passed
node --check web/js/app.js && node --check web/js/charts.js && node --check web/js/icons.js
```

- `verify_web.py`는 **발표 DB가 아닌 임시 SQLite DB**와 빈 포트의 임시 서버를 사용합니다. 낙상 타이머는 검증 속도를 위해 8초/8초로 단축합니다.
- 자동 검증 결과: **79/79 통과**, 스크린샷 23개, 페이지 예외 0. 리포트: `web/verification_report.json`
- 브라우저: 로컬 캐시의 Playwright Chromium 실행 파일. 뷰포트: 복지사 1360×950, 어르신·보호자 390×844.
- 콘솔에는 로그인 전 `/api/me` 401과 의도적인 복지 조회 네트워크 차단(`ERR_FAILED`), 서버 중단 시험(`ERR_CONNECTION_REFUSED`)만 예상 오류로 나타납니다.
- 기존 백엔드 테스트: `142 passed in 42.48s` (웹 작업 후 재실행).

## 백엔드·데이터 부재로 임의 생성하지 않은 항목

1. **승인된 실제 공공데이터/복지 API 없음** — `/api/welfare/search`는 현재 `DEMO-` 가상 자료와 로컬 시험 시나리오만 제공합니다. 실제 자격·신청 방법·문의처·기관 주소·급식소·배달 가능 여부는 `확인 필요`로 표시하며, 앱 LLM 요약은 사용하지 않습니다(외부 호출 0회).
2. **상담 건 보호자 응답 마감 시각/남은 시간 필드 없음** — 상담 건(`cases`) 응답에는 마감 시각이 없어 보호자 화면에 가짜 카운트다운을 두지 않고 “별도 마감 시간이 없습니다”라고 표시합니다. 남은 시간 카운트다운은 `fall_event.remaining_response_seconds`가 실제로 있는 가상 낙상 시연에만 표시합니다.
3. **가상 A/B/C 일별 데이터의 시간대별 걸음·압력 기반 보행 특징 없음** — `hourly_metrics`가 null이고 `gait-stability` 지표가 `unconfirmed`입니다. 화면은 0으로 채우지 않고 “미관측”과 안내를 표시합니다. 센서 일별 기록이 쌓인 경우에만 표시됩니다.
4. **종합 위험 점수 산식 없음** — `score_rubric.total`이 null이며 합산 보류입니다. 웹은 점수/등급을 만들지 않고 “점수 대신, 근거를 봅니다”로 표시합니다.
5. **실제 낙상 감지·확률·정확도·외부 연락·119 신고 없음(의도적 범위 제외)** — 가상 낙상 의심 시연 이벤트만 있으며 실제 감지 성능을 암시하는 수치를 표시하지 않습니다.
6. **실측 하드웨어·펌웨어·실측 보정·보행 안정성 실측 임계값 미검증** — 기존 백엔드가 주는 보정/출처 라벨과 `demo_unvalidated` 표시를 그대로 노출합니다.
7. **긴급 도움 집계 전용 API 없음** — 복지사 대시보드의 긴급 도움 수는 `/api/realtime`의 `fall_event`에서 클라이언트가 파생합니다. 별도 점수/등급이 아닙니다.

## 알려진 주의사항

- `web/serve.py`로 서빙할 때 API가 직렬화되므로 동시 요청은 순차 처리됩니다. 로컬 시연 규모(1초 polling 3~4계정 + 버튼 조작)에는 충분하지만, 대규모 동시 사용을 위한 설계가 아닙니다.
- 기존 백엔드의 완료된 낙상 이벤트는 `is_active`가 즉시 0으로 바뀌지 않는 경우가 있어, 웹은 완료 직후 `/api/fall-events/reset`으로 다음 시연을 준비하고 트리거 응답이 완료 이벤트 중복이면 자동 초기화 후 한 번 재시도합니다.
- 발표 자료에는 가상 시연·비진단 고지와 `DEMO-` 가상 복지 자료 표시를 유지해 주세요.
- 검증 기록·요청/과정: `web/BUILD_LOG.md`, 최종 보고: `web/REPORT.md`.
