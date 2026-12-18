# 효자신 프론트엔드 ↔ telescopefish-backend-v3 연동 호환성 분석

- **작성**: 2026-12-19
- **업데이트**: 2026-12-19 — 실제 v3 연동 웹(`web_v3/`, 8100) 구현·검증 현황은 문서 끝 **13절** 참고. (0~12절은 분석 당시 스냅샷이며, 13절이 최신 구현 상태입니다.)
- **분석 대상**
  - 기존 프론트엔드: `static/` (효자신 v2, `static/js/{core,charts,login,elder,guardian,worker}.js`, `static/app.js`)
  - 기존 데모 백엔드: `app/` (Python stdlib HTTP + SQLite, `/api/*`, 쿠키 세션)
  - 신규 백엔드 설계: `telescopefish-backend-v3/` — `CLAUDE.md`, `docs/api-db-spec.md`, `docs/functional-spec.md`, `docs/features/*`, `docs/backend/*`(B01~B07), `docs/gait-signals.md`, `docs/service-matching.md`, `server/` 코드
- **전제**: 신규 백엔드는 아직 개발 중이므로 **실제 연결·백엔드 수정은 하지 않았고**, 기존 데모 환경(`app/`, SQLite, `static/`)을 그대로 유지했습니다. 이 문서는 연동 가능 여부와 필요한 수정 사항만 정리합니다.

## 0. 결론 요약

| # | 기준 | 연동 가능 여부 | 핵심 차이 | 예상 작업 |
|---|---|---|---|---|
| 1 | 로그인 | **어댑터 필요** | 아이디·비밀번호 + Bearer 토큰(7일) vs 계정 선택 + HttpOnly 쿠키, `/demo/accounts` 없음 | 중 |
| 2 | 사용자 권한 | **부분 재작성** | `worker/guardian/elder/admin` 4역할, `worker_id`·`guardians`·`consents`·`access_logs` vs `social_worker`·`guardian_links`·`sw_other` | 중 |
| 3 | 대상자 조회 | **부분 재작성** | `/dashboard`·`/participants/{id}/*` 6종 vs `/elders`·`/elders/{id}`·`metrics/daily|hourly`·`score`·`live`·`heatmap`·`me/today`·`me/elders`·`map/risk` | 대 |
| 4 | 실시간 센서 데이터 | **부분 재작성(대)** | `/api/realtime` 통합 스냅샷·4모델 비교·IMU 시계열 vs `/elders/{id}/live`(최근 10초 FSR 4채널) + `/ingest/batch`(9칸) | 대 |
| 5 | 보행 분석 | **부분 재작성** | `baseline/trends/gait-stability/anomalies` + MAD/CUSUM 상세 vs `daily_metrics`·`score`(0~100)·`gait-profile`·`deviation`·`heatmap` | 대 |
| 6 | 안부 확인 | **부분 재작성** | 케이스 5단계·보호자 응답 3종·확인 단계 vs `checkins`(대상 guardian/elder, 30초 마감, `ok/needs_help/no_contact/no_answer/cancelled`, 늦은 답) + 자동 요청 | 대 |
| 7 | 긴급 도움 요청 | **부분 재작성 + 대응 없음** | `help-request`/`fall-events`(시연 타이머 15/20초, 접수·완료) vs `POST /me/reports {kind:"sos"}`(60초 중복, 즉시 escalated) — **낙상 시연 API·일반 상태 기록 API는 v3에 없음** | 대 |
| 8 | 복지서비스 추천 | **부분 재작성** | `/welfare/search`(DEMO- 3단계, `lookup_id`, 근거 연결) vs `/welfare/services`·`/places/nearby`·`/weather/alerts`·`/agent/ask`(RAG·분류·후보 그룹·`cited_from`) | 대 |
| 9 | 상담 기록 | **부분 재작성** | `consultation`(텍스트·희망 지원·재연락·이용 여부, 버전 이력, 확인 후 저장) vs `consults`(`summary`·`decision`·`services[]`·`next_action`·`next_date`) + `service_links`·`/me/services` | 대 |
| 10 | 알림 기능 | **부분 재작성** | 목록만(읽음 API 없음), `message`·`kind` 4종, Push 없음 vs `{items, unread}`·`POST /notifications/read`·5종 `kind`·Web Push(VAPID)·outbox | 중 |

**즉시 그대로 재사용 가능한 영역은 없습니다.** 인증·응답 형식·식별자·상태값·도메인 모델이 모두 달라, v3 연동 시에는 **API 어댑터 계층(권장)** 또는 화면별 데이터 매핑 재작성이 필요합니다. 반면 화면 구조(어르신 6버튼·긴급 요청, 보호자 안부 응답, 복지사 오늘/추이/케이스/상세)와 v3 기능 명세(I6/I7, H1/H5/H6, B/C/D/E/F)는 방향이 일치하므로 **디자인·레이아웃은 유지하고 데이터 계층을 교체**하는 방식이 현실적입니다.

## 0-1. v3 현재 구현 현황 (분석 시점 스냅샷)

- `telescopefish-backend-v3/server/README.md` 기준: **B01-A**(PostgreSQL 32개 업무 테이블, 마이그레이션 001~003) + **B01-B**(FastAPI 기반·인증·시드) 완료. B02+는 스텁이라고 적혀 있으나, 작업 트리(`server/app/elders/`)에는 B02 조회 함수(`list_elders`, `get_elder_detail`, `map_risk`, `me_today`, `me_elders`, `last_report`/`sos` 포함)가 구현되어 있고 라우터도 등록되어 있습니다(개발 진행 중, 테스트·README 미반영).
- 실제 구현된 라우트(스냅샷): `GET /api/v1/health`, `POST /api/v1/auth/login`, `GET /api/v1/me`, `GET /api/v1/elders`, `GET /api/v1/elders/{id}`, `GET /api/v1/map/risk`, `GET /api/v1/me/today`, `GET /api/v1/me/elders`.
- 스텁(`NotImplementedError`): `app/cases`, `app/analysis`, `app/ingest`, `app/welfare`, `app/agent`, `app/notifications` 서비스. `cases`·`reports`·`checkins`·`consults`·`welfare`·`agent`·`ingest`·`replay`·`demo`·`push` 라우터는 아직 없음.
- `server/`는 FastAPI + PostgreSQL(Supabase `care_app` 스키마, psycopg 3)이고, 기존 데모 서버(Python stdlib + SQLite)와는 **별도 프로세스·별도 DB·별도 인증**입니다. `web/`(React 19 + Vite, mock 중심)은 v3 패키지에 포함된 이전 시험용 프론트이며 최신 `POST /me/reports` 등을 아직 반영하지 않았습니다.
- 따라서 “연동 가능” 판정은 **설계 명세(`docs/api-db-spec.md`) 기준**이며, 실제 연동 시점에는 B02~B07 구현·테스트 완료 여부를 다시 확인해야 합니다.

## 0-2. 공통 차이 (모든 화면에 영향)

| 항목 | 현재 프론트 + 데모 백엔드 | v3 신규 백엔드 | 영향 |
|---|---|---|---|
| API 기본 경로 | same-origin `/api/*` | `/api/v1/*` (FastAPI, Render) | 모든 fetch 경로 수정 또는 어댑터 |
| 인증 | `POST /api/login {account_id}` → `HttpOnly` 쿠키 `walkcare_session` | `POST /api/v1/auth/login {username, password}` → `{token, role, user_id, elder_id}` + `Authorization: Bearer` (7일) | `HY.api` 공통 계층 수정, 토큰 저장(보호자·어르신 localStorage / 복지사·관리자 sessionStorage 권장) |
| 로그아웃 | `POST /api/logout` (서버 세션 삭제) | 전용 API 없음(클라이언트 토큰 삭제 + `DELETE /push/subscribe`) | 로그아웃 처리 변경 |
| 역할 | `social_worker`, `elder`, `guardian` | `worker`, `guardian`, `elder`, `admin` | 역할명 매핑, `/admin` 화면 신설 필요 |
| 계정 목록 | `GET /api/demo/accounts` (비밀번호 없음) | 없음. 시드 계정 `worker1`, `guardian1~3`, `elder1~2`, `admin1` + `DEMO_PASSWORD` | 로그인 화면을 아이디·비밀번호 입력(또는 시연용 빠른 선택 + 고정 비밀번호)으로 변경 |
| 식별자 | 참여자 `A/B/C`, 케이스 `case-...`, 계정 문자열 ID | `elder_id` 정수(1~9, alias `어르신 A`~`시연자`), 케이스 정수 ID, `user_id` 정수 | 라우트 파라미터·표시명·매핑 테이블 필요 |
| 오류 형식 | `{error:{code,message,details?}}` (예: `login_required`, `forbidden`) | `{error:{code,message,detail}}` (`VALIDATION`, `UNAUTHORIZED`, `FORBIDDEN`, `NOT_FOUND`, `CONFLICT`, `UPSTREAM`). FastAPI 422 → 400 `VALIDATION` | `HY.api` 오류 처리·문구 매핑 |
| 목록 응답 | 배열 또는 `{participants:[...]}` 등 화면별 형태 | `{items:[...], next_cursor}` 기본 50개 | 데이터 추출부 수정 |
| 시각 | UTC ISO(`+00:00`) | KST ISO(`+09:00`, 예: `2026-12-19T03:12:00+09:00`), 원시 센서만 epoch ms | 표시는 브라우저 로컬 변환으로 대부분 호환. 날짜 경계(KST 0시) 로직 확인 |
| 출처 | `virtual_demo_30d`, `sensor_simulator`, `arduino_realtime`, `simul_public_replay` | `slipper`, `replay`, `virtual` (대상자별 단일 `selected_source`) | 출처 배지·선택 UI 매핑. 현재의 “출처 선택” UI는 v3에서 서버가 자동 선택 |
| 폴링 | 전 역할 `/api/realtime` 1초 | 리소스별: `/elders` 5초, `/cases` 3초, `/cases/{id}` 2초, `/live` 1초, `/checkins` 2초, `/notifications` 5초, `/me/elders` 1분 | polling 루프 재구성 |
| 데이터 규모 | 가상 A/B/C 30일 + 시뮬레이터 + SIMUL 공개 재생 | 가상 A~H 8명 + 시연자(실측) + B 하루 압축(5초/일) + Zenodo 인솔 재생 | 대상자 목록·상세·시연 관리 화면 재구성 |
| ML/분석 | CNN-LSTM·1D-CNN·XGBoost·LR 4모델 걷기/서기 + 규칙 비교 | 걷기/서기 ML 모델 없음. 개인별 평소 걸음 학습(`gait-profile`/`deviation`) + 자세·무동작 규칙 + 기준선 통계(MAD/CUSUM) + 돌봄 필요도 점수 | 실시간 AI 분석 화면·4모델 비교표는 v3에서 대응 없음 |

---

## 1. 로그인

- **현재 프론트**: `GET /api/demo/accounts`로 계정 목록을 받아 역할 탭(어르신/보호자/복지사) → 계정 버튼 클릭 → `POST /api/login {account_id}` → 서버가 `HttpOnly` 쿠키 설정 → `GET /api/me`로 세션 확인. 로그아웃은 `POST /api/logout`.
- **v3 설계**: `POST /api/v1/auth/login {username, password}` → `{token, role, user_id, elder_id}`. 이후 모든 요청에 `Authorization: Bearer <token>`. `GET /api/v1/me` → `{user_id, role, display_name, elders:[{id, alias}]}`. 토큰 7일, 로그아웃 API 없음. 계정은 시드 7개(`worker1`, `guardian1~3`, `elder1~2`, `admin1`)이며 비밀번호는 `DEMO_PASSWORD`.
- **호환성**: **어댑터 필요** (v3 B01 구현 완료).

| 불일치 항목 | 현재 | v3 | 필요 조치 |
|---|---|---|---|
| 로그인 수단 | 계정 ID 선택(비밀번호 없음) | `username` + `password` | 로그인 화면에 비밀번호 입력 추가(또는 시연 계정 선택 시 고정 비밀번호 자동 입력). `GET /demo/accounts` 제거 |
| 세션 전달 | HttpOnly 쿠키 | Bearer 토큰 | `HY.api`에 토큰 헤더 추가, 저장 위치 분리(보호자·어르신 지속 / 복지사·관리자 탭 종료 시 삭제) |
| `me` 응답 | `{account:{id, role, display_name, title, participant_id, assigned_participant_ids}}` | `{user_id, role, display_name, elders:[{id, alias}]}` | `HY.state.account` 정규화 어댑터 |
| 역할 값 | `social_worker` | `worker` (+ `admin`) | 역할 매핑. `/worker`, `/guardian`, `/elder`, `/admin` 라우트 |
| 로그아웃 | 서버 세션 삭제 | 토큰 폐기 + Push 구독 해제 | 클라이언트 로그아웃 처리, `DELETE /push/subscribe` 연동 |
| 계정 표시명 | `어르신 B (가상)`, `김복지 (가상)` | `어르신 계정 1/2`, `복지사`, `보호자 1~3`, `시연 관리자` | 화면 문구·시연 계정 안내 갱신 |

## 2. 사용자 권한

- **현재**: `social_worker`는 `social_worker_assignments`(A·B·C), `elder`는 본인 `participant_id`, `guardian`은 `guardian_links`(활성 공유). 권한 위반은 403 `forbidden`. 권한 시험용 `sw_other`(미배정) 계정 존재. 동의 철회는 `POST /api/participants/{id}/withdraw`만 존재.
- **v3**: 4역할(`worker`, `guardian`, `elder`, `admin`). `elders.worker_id`로 담당 복지사, `guardians(elder_id, user_id, relation, priority)`로 보호자 연결, `consents(elder_id, scope=gait|guardian_alert, granted)`로 동의 관리, `access_logs`에 대상자 상세 조회 기록. `admin`은 `/elders` 조회·`/replay/*`·`/demo/*`·`/admin/cache/refresh`·`PUT /elders/{id}/consent` 담당. 보호자·어르신은 연결된 대상자만 조회(서버 403).
- **호환성**: **부분 재작성**.

| 불일치 항목 | 현재 | v3 | 필요 조치 |
|---|---|---|---|
| 역할 체계 | 3역할 | 4역할(+`admin`) | `admin` 시연 관리 화면 신설(현재 복지사 화면의 “시연 관리” 메뉴를 `/admin`으로 분리) |
| 담당 배정 | `assigned_participant_ids` | `elders.worker_id` | `me.elders`/`elders` 목록 기준으로 담당 범위 판단 |
| 보호자 연결 | `guardian_links.active` | `guardians` + `consents(guardian_alert)` | 공유 중단/재개를 동의 API(`PUT /elders/{id}/consent`)로 전환 |
| 동의 관리 | 철회 API만 존재 | `gait`·`guardian_alert` 동의 이력, 철회 시 수집·알림 즉시 중단 | 관리자/복지사 동의 UI 추가, 보호자 화면은 `guardian_alert` 미동의 시 목록 제외 |
| 접근 기록 | 없음 | `access_logs`(상세 조회 시 기록) | 프론트 변경 없음(서버 책임). 개인정보 최소화 유지 |
| 권한 시험 계정 | `sw_other` | 별도 미배정 계정 없음(시드 기준) | 시연 계정 안내 갱신 |

## 3. 대상자 조회

- **현재 프론트 사용 API**
  - 복지사: `GET /api/dashboard`(A/B/C별 `today`, `baseline`, `timeline`, `case`, `guardian_response`, `consultation`, `evaluation`), `GET /api/participants/{id}/{baseline|daily|trends|gait-stability|anomalies|observation-status}`(출처 선택 쿼리), `GET /api/cases/{id}`.
  - 보호자: `GET /api/guardian/summary`(`summary.today_steps`, `baseline_m`, `decrease_rate_pct`, `activity_status`, `reason`, `next_action`, `last_observation_date`, `case`, `my_responses`).
  - 어르신: `GET /api/elder/overview`(`today`, `case`, `my_responses`, `check_in_question`).
- **v3 설계**
  - `GET /elders?sort=care_score&region=11140` → `{items:[{id, alias, age, dong, care_score, level, trend, open_case_id, collection:{status,last_received_at}, last_report, sos}], next_cursor}`. `collection.status`: `ok|stale|virtual|none|withdrawn`. `level`: `low|watch|high`. `trend`: `sudden_drop|gradual_decline|stable|forming`.
  - `GET /elders/{id}` → 목록 항목 + `consent:{gait,guardian_alert}`, `guardian:{relation}|null`, `virtual_history:[{name,status}]`, `last_report`, `sos`.
  - `GET /elders/{id}/metrics/daily?from&to` → `{items:[{date, source, valid, steps, active_min, still_max_min, night_still_min, stance_diff_pct, stride_diff_pct, stride_cv_pct, heel_to_ball_ms, load_ratio_lr, stride_length, gait_changed, gait_out, gait_valid, missing_reason}], baseline:{steps,status,metrics}, change_date}`.
  - `GET /elders/{id}/metrics/hourly?date=` → `{items:[{hour, steps}]}` 24개.
  - `GET /elders/{id}/score` → `{score, level, computed_at, weights_version, components:[{key, weight, points, evidence}], missing}` (활동 40·안정성 20·복지 공백 30·환경 10).
  - `GET /elders/{id}/live`, `/heatmap`, `/gait-profile`; `GET /map/risk`; `GET /me/today`; `GET /me/elders`.
- **호환성**: **부분 재작성** (v3 B02 코드 일부 구현 중, 나머지 B05 필요).

| 현재 데이터/화면 | v3 대응 | 불일치·필요 조치 |
|---|---|---|
| `dashboard.participants[]` (A/B/C) | `GET /elders` `items[]` | 필드명·구조 전면 변경. `activity_status`/`result_status` → `trend`/`level`/`care_score`/`collection.status`. “확인 필요/답변 기다리는 중/수집 끊김” KPI 재정의 필요(아래 참고) |
| `today.steps`, `today.m`, `decrease_rate_pct` | `metrics/daily`의 최신 `steps`, `baseline.steps`, `change_date` | 감소율은 `daily`·`score` 근거 문장에서 계산하거나 `score.components[activity].evidence` 표시. `decrease_rate_pct` 직접 필드 없음 |
| `today.activity_signal`, `signal_rules`, `z`, `d`, `s`, `z_streak`, `d_streak` | `trend`(`sudden_drop`/`gradual_decline`), `score.components`, `baseline` | Z/d/S 원시값은 v3 공개 API에 없음. 상세 분석의 “이상 탐지 상세”는 `trend`·`change_date`·`score` 근거·`daily.gait_changed`로 대체 |
| `baseline_metrics` 11종(걸음·활동 시간·정지·걸음 간격·접지 시간·비대칭·뒤꿈치→발볼) | `metrics/daily`의 `active_min`, `still_max_min`, `night_still_min`, `stance_diff_pct`, `stride_diff_pct`, `stride_cv_pct`, `heel_to_ball_ms`, `load_ratio_lr` + `baseline.metrics` | 지표 이름·단위 매핑 필요(초↔분, 비율↔% 등). `stride_length`(보폭)은 항상 `null`/미확인 |
| `gait-stability` 6지표(변동계수·비대칭·이동 시간 등) | `metrics/daily` + `baseline.metrics` + `live.deviation` + `gait-profile` | 별도 엔드포인트 없음. 안정성 화면을 `daily`/`live`/`gait-profile` 조합으로 재구성 |
| `anomalies`(signals/device_events/history/transitions) | `cases`의 `reasons[]`/`case_events`, `daily.valid`/`missing_reason`, `trend`/`change_date` | 별도 이상 탐지 이력 API 없음. 케이스 사유·일별 `valid`/`missing_reason`으로 대체 |
| `observation-status`(유효/결측/불충분 일수, `quality_counts`) | `daily.items[].valid`, `missing_reason`, `collection.status` | 일별 유효 기준이 v3는 `wear_min>=60`(demo-1) 등으로 구체화. “관측 불충분” 사유 매핑 필요 |
| `source` 선택(가상/시뮬레이터/실측/공개 재생) | 서버가 `selected_source` 자동 선택(`slipper` > `replay` > `virtual`) | 프론트 출처 선택 드롭다운 제거(또는 표시 전용). `source` 값 매핑 |
| `score_rubric`(합산 보류) | `GET /elders/{id}/score`(실제 점수·근거·누락) | 현재 “돌봄 필요도 근거(합산 보류)” 카드를 실제 점수·구성요소·근거 문장으로 교체 |
| `guardian/summary`(걸음 수·평소·감소율·이유) | `GET /me/elders`(`activity: usual|less|forming|unknown`, `source`, `last_recorded_at`, `last_report`, `sos`) | **보호자에게 걸음 수·점수를 주지 않는 v3 정책과 충돌.** 현재 보호자 화면의 “오늘 1,550걸음/평소 4,000걸음/61% 적어요” 카드는 v3에서 “평소보다 줄어듦/평소와 비슷함” 한 줄 + 마지막 기록 시각으로 축소해야 함 |
| `elder/overview`(`today.steps`, `m`, `case`, `check_in_question`) | `GET /me/today`(`alias, steps, source, missing_reason, slipper:{L,R,last_received_at}, pending_checkin, last_report`) | 평소 걸음 비교(`m`) 없음 → 어르신 화면의 비교 막대는 v3에서 “오늘 걸음 + 기록 없음/있음” 중심으로 단순화 필요. `slipper` 좌우 연결 상태 표시 추가 |
| `GET /api/dashboard` 알림 | `GET /notifications` | 분리 |
| 동별 위험도 지도 | `GET /map/risk` | 현재 프론트에 없음 → v3 연동 시 추가 가능(선택) |
| 개인별 heatmap | `GET /elders/{id}/heatmap` | 현재 프론트의 발바닥 SVG(4센서)와 별개. 공개 인솔 재생 자료가 준비된 경우에만 표시 |

**KPI 재정의 제안(v3 연동 시)**: 현재 “확인 필요 = 활동 신호·보호자 응답 도착”, “답변 기다리는 중 = 보호자 응답 대기”, “수집 끊김 = 결측/불충분” → v3에서는 `sos.seen=false` 우선, `level=high/watch`, `collection.status=stale/none/withdrawn`, `open_case` 상태(`escalated`/`checking`) 기준으로 재정의해야 합니다.

## 4. 실시간 센서 데이터

- **현재 프론트/데모 백엔드**
  - `GET /api/realtime` 1초 polling: 역할별 스냅샷(`display`, `connection_status`, `wear_label`, `steps`, `pressure`, `imu_series`(좌우 60샘플 6축), `ml`/`ml_models`(4모델 확률·추론 시간), `model_agreement`, `model_rule`, `gait_features`, `pressure_sensors`, `activity_history`, `source`, `replay`, `fall_event`).
  - 센서 입력: `POST /api/sensor/sessions`, `POST /api/sensor/packets`(11칸 행, 좌우 별도 세션, 1초 50행, `X-Device-Token`), `POST /api/sensor/calibrations`.
  - SIMUL 재생: `GET /api/replay/catalog`, `GET /api/replay/status`, `POST /api/replay/{start,pause,resume,stop}`(대상자 A/B/C, SIMUL 참여자·파일·배속).
  - 화면: 실시간 AI 분석(발바닥 SVG 4센서, 현재 상태, 누적 걸음, 가속도·각속도 그래프, AI 예측, 모델별 비교 접기), 상세 분석의 실시간 원시 데이터.
- **v3 설계**
  - `POST /api/v1/ingest/batch`(슬리퍼, `X-Device-Key`): `device_id`(`SL01-L/R`), `side`(`L/R`), `fw`, `boot`, `hz=50`, `seq`, `t0_ms`, `clock`, `rssi`, `samples`(9칸: `[t, ax, ay, az, gx, gy, gz, fsr_heel, fsr_ball]`, MPU-6050 원시 정수), `events`(`heel_strike`, `ball_load`, `toe_off`), `minute`, `alert`(`no_motion`). 응답 `{stored, seq, duplicate, server_ms}`. 동의 철회 시 `{stored:false, reason:"consent_withdrawn"}`.
  - `GET /elders/{id}/live`(1초 polling): `{hz, window_s, received_at, L:{heel:[], ball:[]}|null, R:..., deviation:{status, window_s, features:[{key,label,unit,value,usual,z,out}], profile_version, reason}|null}` — 최근 10초 FSR 4채널 배열과 개인 학습 이탈 여부.
  - `GET /elders/{id}/heatmap`: 공개 인솔 재생 프레임(`points`, `frames`).
  - `POST /replay/start {elder_id, dataset, subject, speed}`, `POST /replay/stop {elder_id}`, `GET /replay/status {running, elder_id, dataset, subject, speed, progress}` (admin).
  - `PUT/GET /elders/{id}/gait-profile`(개인 학습 결과), `POST /demo/timeline/start`, `GET /demo/timeline`.
- **호환성**: **부분 재작성(대)**. v3 B05·B07 미구현.

| 현재 기능 | v3 대응 | 불일치·필요 조치 |
|---|---|---|
| `/api/realtime` 통합 스냅샷 | `/elders/{id}/live` + `/me/today` + `/elders` | 통합 스냅샷 없음. 화면별로 필요한 API를 조합 polling |
| 현재 활동 상태(걷기/서기, CNN-LSTM 등 4모델) | **대응 없음** | v3는 걷기/서기 ML 모델을 쓰지 않음. `live.deviation`(평소와 비슷/달라짐/알 수 없음)과 `minute_stats` 기반 걸음·정지로 대체. 실시간 AI 분석의 “AI 예측(걷기/서기)”, “모델별 실시간 추론 비교” 표는 v3에서 삭제하거나 별도 시연 모듈로 분리해야 함 |
| 가속도·각속도 시계열 그래프 | **대응 없음** (`/live`는 FSR heel/ball 배열만 제공) | v3 공개 API에는 IMU 시계열이 없음. 그래프를 유지하려면 v3에 `/live` 확장(IMU 최근 N샘플) 또는 별도 엔드포인트가 필요함을 백엔드에 요청 |
| 발바닥 4센서 압력(뒤꿈치·발볼) | `/live`의 `L/R.heel[]`, `ball[]` (최근 10초) | **매핑 가능**. 값은 ADC 원시값(0~4095)이므로 현재의 0~1 정규화 색상 스케일 대신 상대 강도/정규화 변환 필요. 공개 재생은 압력이 없어 `null` 처리 |
| 발바닥 전체 압력 히트맵 | `GET /elders/{id}/heatmap` | 공개 인솔(Zenodo) 재생 자료가 준비된 경우에만 표시. “이 어르신의 기록이 아닙니다” 문구 필수 |
| 세션 걸음 수(규칙 기반) | `minute_stats`/`daily_metrics`의 `steps`, `/me/today.steps` | 실시간 “누적 걸음”은 `today.steps` 또는 `live`에 없음 → `/me/today` 2초 polling 등으로 대체 |
| 연결 상태(connected/stale/offline) | `collection.status`(`ok|stale|none|withdrawn|virtual`), `me/today.slipper:{L,R,last_received_at}` | `stale` 기준 10분(현재 2.5초/6초). 어르신 화면 “끊겼을 때만” 표시는 `slipper.L/R=false`로 매핑 |
| 착용 상태·보정 상태 | `wear_min`/`valid`/`missing_reason`, `gait-profile`(학습 전) | 현재의 `wear_label`, `calibration`(시뮬레이터/실측 보정 아님) 표시는 v3에서 `source`·`gait-profile` 유무로 대체 |
| SIMUL 재생 제어 | `POST /replay/start {elder_id, dataset, subject, speed}`, `stop {elder_id}`, `GET /replay/status` | 요청·응답 필드가 다름(현재 `participant_id`, `simul_participant_id`, `file`, `speed`). `pause/resume` 없음. `admin` 역할 필요. 재생 중 `source=replay` |
| 센서 시뮬레이터 | `ingest/batch` 규격(9칸 samples, `X-Device-Key`, `boot/seq`) | 현재 `simulator.py`는 11칸·`/api/sensor/packets`용 → v3용 별도 시뮬레이터/변환기 필요 |
| 낙상 의심 시연(`fall_event`) | **대응 없음** | v3는 `posture`/`no_motion` 규칙 + 보호자 안부 요청으로 처리하며, 현재의 “가상 낙상 의심 시연”(15/20초 타이머, 접수·완료·초기화) API는 없음 |

## 5. 보행 분석

- **현재 프론트/데모 백엔드**: `baseline`(28일 기준선·11지표·7/28일 추세·시간대별), `daily`(30일 일별), `trends`, `gait-stability`(6지표·임계값), `anomalies`(signals/device_events/history), `observation-status`. 화면: 보행 추이(7/28일), 개인별 상세 요약/상세 분석(기준선 지표 표, 이상 탐지 Z·d·S, 보행 안정성, 시간대별 활동, 30일 막대).
- **v3 설계**: `metrics/daily`(일별 지표·`baseline`·`change_date`·`gait_changed`/`gait_out`/`gait_valid`·`missing_reason`), `metrics/hourly`, `score`(0~100, `level`, `components` 4개·`evidence`·`missing`), `gait-profile`(개인 학습 10초/30초), `live.deviation`, `heatmap`. 판정 규칙: 최근 28유효일 중앙값·MAD(최소 5일), 급락(z≤−3.5 2일 연속 + 첫날 25% 감소), 점진 하락(CUSUM 4σ, 5일 이상, 최근 7일 중앙값 20% 감소), `wear_min>=60` 유효 기준(demo-1), `coverage_pct` 없음.
- **호환성**: **부분 재작성**.

| 현재 | v3 | 필요 조치 |
|---|---|---|
| `baseline_metrics` 표(최신·중앙값·변화율·Modified Z·유효 관측·상태) | `metrics/daily` + `baseline.metrics` + `score.components` | 표를 `daily` 최신값·`baseline`·`score` 근거 중심으로 재구성. Modified Z·CUSUM 원시값은 v3 공개 API에 없음 |
| 30일 일별 막대(`steps`, `m`, `activity_signal`, `device_check`, `observation_quality`) | `metrics/daily.items[]`(`steps`, `valid`, `source`, `missing_reason`, `gait_changed`) + `baseline.steps` + `change_date` | 신호일은 `change_date` 이후/`trend`·`gait_changed`로 표시. 결측은 `valid=false`/`steps=null` → 빗금. `source` 혼합 금지 |
| 보행 추이 7/28일 카드(평소·현재·감소율·신호) | `GET /elders`(`trend`, `care_score`, `level`) + 대상자별 `metrics/daily` | 대상자 수가 8명으로 늘어나 목록·차트 레이아웃 조정 필요. 감소율은 `change_date` 전후 값으로 계산하거나 `score` 근거 문장 사용 |
| 보행 안정성 6지표(`step_interval_cv`, 비대칭, 뒤꿈치→발볼 등) | `daily`의 `stance_diff_pct`, `stride_diff_pct`, `stride_cv_pct`, `heel_to_ball_ms`, `load_ratio_lr` + `baseline.metrics` + `live.deviation` | 지표명·단위 매핑. `gait-profile`/`deviation`은 개인 학습 완료 후에만 값 존재(학습 전 “아직 학습하지 않았습니다”) |
| 이상 탐지(Z/d/S, signals, device_events, history 30일) | `trend`/`change_date`/`cases.reasons`/`case_events`/`daily.valid`·`missing_reason` | 별도 이상 탐지 API 없음 → 케이스 사유·일별 품질·`score` 근거로 대체. Z/d/S 표는 제거 또는 백엔드에 상세 API 요청 |
| 돌봄 필요도 “합산 보류” | `GET /elders/{id}/score`(실제 점수·항목별 점수·근거·누락) | 실제 점수 카드로 교체. `weights_version` 표시 |
| 시간대별 평소 활동량(가상 일별은 전부 미측정) | `metrics/hourly?date=`(마지막 기록일 24시간) | “평소 시간대별 기준선”이 아니라 “선택 날짜의 시간대별 걸음”으로 의미 변경 |
| 출처 선택(가상/시뮬레이터/실측/공개 재생) | 서버 `selected_source` 자동 | 선택 UI 제거, 출처 배지 표시만 |
| 하루 압축 시연(현재 없음) | `POST /demo/timeline/start`, `GET /demo/timeline` | 시연 관리 화면에 추가(가상 B, 5초/일) |

## 6. 안부 확인

- **현재 프론트/데모 백엔드**
  - 케이스 상태: `guardian_pending` → `guardian_responded` → `social_worker_confirmed` → `consult_saved` → `recontact_planned`(+`participation_withdrawn`). 케이스는 활동 신호·기기 결측 시 자동 생성.
  - 보호자 응답: `POST /api/cases/{id}/guardian-response {response_type: ok|request_review|decline_sharing, message}`. `request_review`만 복지사 인계, `decline_sharing`은 공유 중단.
  - 복지사: `POST /api/cases/{id}/confirm`(보호자 응답 확인 단계 필요), `POST /api/cases/{id}/consultation`(확인 후 저장 가능).
  - 어르신: `GET /api/elder/overview`의 `case`·`check_in_question`(고정 문구), `POST /api/elder/respond {ok|need_help|help_request}`. 별도 마감 시간 없음.
  - 낙상 시연: `fall-events`(본인 15초 → 보호자 20초 → 복지사 인계, 접수·완료·초기화).
- **v3 설계**
  - 케이스 상태: `candidate` → `checking` → `escalated` → `consulting` → `closed`. `trigger`: `sudden_drop|gradual_decline|threshold|posture|edge_alert|manual|sos`. `reasons[]`, `skipped_guardian`, `escalated_at`, `escalate_reason`.
  - 안부 요청: `POST /cases/{id}/checkins {target:"guardian"|"elder", deadline_s}` → `{id, status, deadline_at}`. `GET /checkins`(보호자·어르신: 미응답 `items` + 최근 종료 `last`), `POST /checkins/{id}/answer {result: ok|needs_help|no_contact, note}` → `{id, status, result}` (마감 후 `status:"late"`).
  - 서버 자동 요청: `posture`, `no_motion`, `sudden_drop` → 보호자에게 자동 요청(30초 마감), 무응답 시 `no_answer` 후 `escalated`. `gradual_decline`·`threshold`는 복지사가 버튼으로 요청. **점수가 높아도 보호자를 건너뛰지 않음**(보호자 없음/`guardian_alert` 미동의만 바로 `escalated`, `skipped_guardian=true`).
  - 응답 결과: `ok` → `checking` 유지(복지사가 상담으로 마무리), `needs_help`/`no_contact` → 즉시 `escalated`. 늦은 답은 `late_result`/`late_note`/`late_at`에 별도 저장, 상태 되돌리지 않음.
  - `GET /me/today.pending_checkin`, `GET /me/elders`의 `activity`·`last`.
- **호환성**: **부분 재작성** (v3 B03 미구현).

| 현재 | v3 | 필요 조치 |
|---|---|---|
| 보호자 응답 3종(`ok`, `request_review`, `decline_sharing`) | `ok`, `needs_help`, `no_contact` | 응답 선택지 교체. “걱정돼요·복지사 확인 요청” → “도움이 필요해요”(`needs_help`), “연락이 안 돼요”(`no_contact`) 추가. **공유 중단은 응답이 아니라 동의 철회(`PUT /elders/{id}/consent {scope:"guardian_alert", granted:false}`)로 이동** |
| 보호자 화면 “안부 확인 요청” 카드(케이스 기반, 마감 없음) | `GET /checkins` 2초 polling, `deadline_at`·남은 시간 표시, `POST /checkins/{id}/answer` | 카드 데이터 소스를 `/checkins`로 변경, 남은 시간 타이머 추가, 마감 후 늦은 답 UI(H6) 추가 |
| 보호자 화면 “처리 상태” 스테퍼(케이스 상태 5단계) | `GET /checkins.last`(`result`, `deadline_at`, `escalated_at`, `escalate_reason`, `can_answer_late`) + `/me/elders` | 케이스 내부 단계(확인·상담·재연락)는 보호자에게 노출되지 않음 → “전달됨/늦은 답/최근 활동 한 줄” 중심으로 단순화 |
| 보호자 화면 “오늘 1,550걸음/평소 4,000” | `GET /me/elders`(`activity`, `source`, `last_recorded_at`) | v3 정책상 걸음 수·점수 비노출 → “평소보다 줄어듦/평소와 비슷함/최근 기록 없음” 한 줄로 변경 |
| 복지사 “보호자 응답 확인” 버튼(`confirm`) | **대응 없음** | v3는 `escalated` 전환 시점에 이미 복지사 단계이며 별도 확인 단계가 없음. 확인 단계 제거, 상담 저장(`consults`)으로 바로 진행 |
| 복지사 `POST /cases/{id}/checkins` 요청 UI | 있음(요청 대상·마감 30초) | 현재 프론트에 없음 → 케이스 화면에 “보호자에게 안부 요청” 버튼 추가(점진 하락·후보 케이스) |
| 어르신 안부 확인 카드(고정 질문, `ok`/`need_help`) | `GET /me/today.pending_checkin`(서버 메시지), `POST /checkins/{id}/answer`(`ok`/`needs_help`) | 질문 문구를 서버 `message`로 표시, 응답 API 변경. “도움이 필요해요” → `needs_help` |
| 어르신 응답 `need_help` = 즉시 인계 | `needs_help` = 즉시 `escalated`(동일) | 유지. 단, 일반 상태 기록(I6)과 분리 필요 |
| 케이스 자동 생성 기준(활동 신호·기기 결측) | 점수 60 이상·변화 판정·`posture`/`no_motion`/`sudden_drop`/`sos` | 케이스 목록·사유 표시를 `trigger`/`reasons` 기준으로 변경 |
| 낙상 시연(15/20초 타이머) | `posture`/`no_motion` 자동 요청(30초 마감) | 시연 API 없음. v3 연동 시 “가상 낙상 시연”은 별도 시연 레이어로 유지하거나 `posture` 모의 입력 + 자동 checkin 흐름으로 대체 |

## 7. 긴급 도움 요청

- **현재 프론트/데모 백엔드**
  - 어르신 긴급 도움 요청: 확인 시트 → `POST /api/elder/help-request {message}` → `elder_responses` 저장 + 열린 케이스 `social_worker_confirmed` 인계(케이스 없으면 복지사 알림만) + `notifications`(복지사, `dedupe_key`로 중복 방지).
  - 가상 낙상 의심 시연: `POST /api/fall-events` → `awaiting_elder_check`(15초) → `awaiting_guardian_check`(20초) → `handed_to_social_worker` → `social_worker_acknowledged` → `completed` / `reset`. `elder-response`, `guardian-response`, `handoff`, `acknowledge`, `complete`, `reset`, `current`, `{id}`, `{id}/history`.
  - 일반 상태 5종은 현재 백엔드에 기록 API가 없어 확인 시트에서 “도움 요청하기”를 선택한 경우에만 `need_help`로 전달(자세한 내용은 `BACKEND_IMPROVEMENTS.md`).
- **v3 설계**
  - `POST /me/reports {kind}` — `kind`: `ok, sick, no_meal, no_sleep, lonely, hospital, sos`.
    - `sos` 외: `elder_reports`에 기록만 하고 케이스·점수·긴급 알림 없음.
    - `sos`: 열린 케이스 없으면 생성(`trigger:"sos"`), 있으면 `reasons`에 추가 후 `escalated`(`escalate_reason:"sos"`). **60초 중복 방지**(새로 만들지 않고 기존 결과 반환). 안부 요청을 만들지 않음.
    - `sos`는 복지사와 (동의한) 보호자 화면에 표시. `GET /me/elders`의 `sos:{created_at, seen}`, `GET /elders`·`/elders/{id}`의 `sos`(미확인 우선 정렬).
  - 낙상 시연(`fall-events`)·접수/완료/초기화 API는 **없음**. 대신 `posture`/`no_motion` 규칙 → 자동 보호자 checkin(30초) → `escalated` 흐름.
- **호환성**: **부분 재작성 + 대응 없음** (v3 B03 미구현).

| 현재 | v3 | 필요 조치 |
|---|---|---|
| `POST /api/elder/help-request` | `POST /me/reports {kind:"sos"}` | API·응답 형식 변경. 60초 중복은 서버 응답 `duplicate` 사용(현재 프론트는 10초 클라이언트 중복 차단) |
| 일반 상태 5종(현재 확인 시트 → `need_help`) | `POST /me/reports {kind:"sick"|"no_meal"|"no_sleep"|"lonely"|"hospital"}` | **v3 연동 시 확인 시트 없이 바로 기록 가능**(인계 없음). 현재 데모 백엔드에서는 `BACKEND_IMPROVEMENTS.md`의 API 추가 필요 |
| 복지사 인계 결과(케이스 `social_worker_confirmed`, 전이 이력) | 케이스 `escalated`/`consulting`, `reasons`, `escalate_reason:"sos"`, `sos.seen` | 복지사 화면의 “접수/완료” 개념이 v3에는 없음(상담 저장·종결로 처리). `sos` 미확인 강조 표시 추가 |
| 낙상 의심 시연 화면(`/worker/fall`) | 대응 없음 | v3 연동 후에도 시연용으로 유지하려면 별도 시연 API/로컬 시뮬레이션 레이어가 필요. v3 범위에서는 `posture` 모의 입력 + 자동 checkin으로 대체 검토 |
| 보호자 낙상 확인 카드(`guardian-response` 3종) | 일반 checkin 응답(`ok`/`needs_help`/`no_contact`) | 시연을 유지할 경우 응답 선택지 매핑 필요. v3 정식 흐름에서는 `GET /checkins` 카드로 통합 |
| 어르신 “119 신고가 아니에요” 안내 | v3 I7 요구사항과 동일 | 현재 확인 시트에 반영됨(유지) |

## 8. 복지서비스 추천

- **현재 프론트/데모 백엔드**
  - `GET /api/welfare/search?region&keyword&scenario&dataset` → `{lookup_id, dataset_label, approved_real_data, steps[], services[], institutions[], cards[], missing[], ai_summary, safety_note, notice}`. 현재 `DEMO-` 가상 자료만 반환(외부 호출 0회).
  - 카드 필드: `card_key, kind, service_id, org_id, title, summary, support_basis, source_type, source_label, original_link, eligibility_label, application_label, contact_label, delivery_label, questions[], is_virtual, source_note`.
  - `POST /api/cases/{id}/welfare-evidence {lookup_id, card_keys}` → `welfare_evidence`에 스냅샷 연결.
  - 화면: 케이스 4단계 “맞춤형 복지서비스 찾기”(지역·키워드 검색, 카드 선택, 상세보기, 상담 근거 연결).
- **v3 설계**
  - `GET /welfare/services?region&target&keyword`(목록), `GET /welfare/services/{service_id}`(상세: `target`, `criteria`, `benefit`, `apply[]`, `contacts[]`, `link`, `has_detail`), `GET /places/nearby?lat&lng&radius_m&types`(또는 `?elder_id=`), `GET /weather/alerts?region=11140`, `POST /admin/cache/refresh`.
  - `POST /agent/ask {case_id, question?}` → `{run_id, answer, classification:{type, measured, label, direction, safety, agrees, rules_version, signals[], questions[]}, facts, recommendations[], unconfirmed[], tool_calls[], empty_sources[], llm, note}`.
  - 추천 항목: `kind(service|place)`, `source(central|local|provider|facility|meal)`, `service_id`/`place_id`, `name`, `reason`, `eligibility:{text,status:"needs_check"}|null`, `apply`, `contact`, `usage(using|needs_check)`, `group(first|check|excluded)`, `group_reason`, `basis`, `summary`, `link`, `facility_group`, `distance_m`, `cited_from:{tool, fetched_at}`.
  - `PATCH /cases/{id} {facts:{ltc_grade, lives_alone, low_income}, need_type}` → LLM 없이 후보 재분류.
  - 상담 저장 시 선택한 서비스·시설을 `services[]`로 전달 → `service_links` 생성. `GET /me/services`, `POST /me/services/{link_id}/request`(보호자 신청 요청).
  - RAG(BM25) + 선택적 LLM, 자격 판정 없음(`needs_check`), 근거 ID·`cited_from` 없는 추천은 서버가 버림.
- **호환성**: **부분 재작성** (v3 B06 미구현).

| 현재 | v3 | 필요 조치 |
|---|---|---|
| `GET /api/welfare/search`(지역·키워드·시나리오) | `POST /agent/ask {case_id}` + `GET /welfare/services`·`/places/nearby` | 검색 UI를 “지원 찾기”(케이스 단위 에이전트 실행)로 변경. 자유 검색이 필요하면 `/welfare/services` 별도 사용 |
| `lookup_id` 기반 `welfare-evidence` 연결 | 상담 저장 `consults.services[]` → `service_links` | 근거 연결 단계 제거, 선택한 추천을 상담 저장 시 함께 전송 |
| 카드 필드(`support_basis`, `eligibility_label`, `application_label`, `contact_label`, `delivery_label`, `questions`) | `reason`, `basis`, `eligibility.text`, `apply`, `contact`, `group`, `group_reason`, `cited_from`, `unconfirmed` | 카드 레이아웃·필드 매핑. “먼저 제안/확인 후 제안/제외” 그룹 표시 추가 |
| `DEMO-` 가상 자료·`is_virtual` | 실제 공공데이터 캐시(`cache: live|sample`) + `source`·`fetched_at` | “가상 DEMO” 배지 → `sample`/`live`·출처·조회 시각 표시 |
| 3단계 조회 과정(`steps[]`) | `tool_calls[]`, `empty_sources[]` | 조회 과정 표시를 도구 호출 목록으로 대체 |
| AI 요약 “사용 안 함” | `answer`(LLM) + `llm` 상태(`ok|skipped|timeout|invalid`)·`note` | LLM 실패 시 “설명 없이 규칙으로 고른 결과” 표시 |
| 복지사가 고른 카드 연결 | `PATCH /cases/{id}` `facts`/`need_type` 재분류 + 상담 `services[]` | 3가지 사실(장기요양등급·혼자 사는지·기초연금) 입력 UI 추가 |
| 보호자 신청 요청 | `GET /me/services`, `POST /me/services/{link_id}/request` | 보호자 화면에 “제안받은 지원·신청 도와주세요” 섹션 추가 |
| 동별 위험도·날씨 특보 | `GET /map/risk`, `GET /weather/alerts` | 복지사 오늘 화면에 특보 배너·동별 카드 추가(선택) |

## 9. 상담 기록

- **현재 프론트/데모 백엔드**
  - `POST /api/cases/{id}/consultation {consultation_text, desired_support, recontact_date, service_usage_status}` → `consultation`(id, version, history[], service_usage_label). 보호자 응답 확인(`confirm`) 후에만 저장 가능. 동일 내용 재저장은 `duplicate`.
  - `POST /api/cases/{id}/recontact {recontact_date}` → 상태 `recontact_planned`.
  - `GET /api/cases/{id}`의 `consultation`·`transitions`·`evidence`·`welfare_evidence`.
  - 화면: 케이스 6단계(③ 희망 지원 → ⑤ 상담 내용 저장 → ⑥ 재연락 일정), 상세 요약의 “최근 상담 기록”.
- **v3 설계**
  - `POST /cases/{id}/consults {summary, decision: link|monitor|false_alarm|no_need, services:[{source, service_id|place_id, name, status:"proposed"}], next_action, next_date}` → 상담·연계를 한 트랜잭션으로 저장. `summary` 필수, `decision:"link"`인데 선택 서비스 없으면 400, 과거 `next_date` 400. `false_alarm`/`no_need` → `closed`, `link`/`monitor` → `consulting`.
  - `GET /cases/{id}/consults`(오래된 순), `GET /cases/{id}`의 `consults[]`·`service_links[]`.
  - `PATCH /service-links/{id} {status}`: `proposed → applied|rejected`, `applied → linked|rejected`, `linked → applied`, `rejected → proposed`. 종결 케이스는 409.
  - `PATCH /cases/{id} {status:"closed", outcome:"linked"|"stable"|"declined"}`.
  - `GET /me/services`, `POST /me/services/{link_id}/request`(보호자).
  - 상담 버전 이력·재연락 전용 API·`service_usage_status`·`desired_support` 필드는 없음.
- **호환성**: **부분 재작성** (v3 B04 미구현).

| 현재 | v3 | 필요 조치 |
|---|---|---|
| `consultation_text` | `summary` | 필드명 변경 |
| `desired_support`(자유 텍스트) | `next_action` + `services[]` | 희망 지원 텍스트를 `next_action` 또는 `summary`에 매핑. 선택한 추천은 `services[]`로 전송 |
| `recontact_date` + `POST /recontact` | `next_date`(상담 저장 시 함께) + `next_action` | 재연락 별도 단계 제거, 상담 저장 폼에 통합 |
| `service_usage_status`(unknown/currently_using/not_using) | `elders.virtual_history`(시연용 가상 이력)·`recommendations[].usage` | 상담 입력에서 제거. “기존 이용 중/이용 여부 모름”은 가상 이력·추천 `usage`로 표시 |
| `decision` 없음 | `link|monitor|false_alarm|no_need` 필수 | 상담 결과 선택 UI 추가(오탐·필요 없음은 자동 종결) |
| 상담 버전·수정 이력(`version`, `history[]`) | 없음(추가 기록 방식, `consults` 행 추가) | 이력 UI 제거 또는 `consults[]` 목록으로 대체 |
| 보호자 응답 확인(`confirm`) 후 상담 저장 | 확인 단계 없음(`escalated`에서 바로 상담) | `confirm` 단계 제거 |
| `welfare_evidence`(케이스에 연결된 근거) | `consults[].services[]` + `service_links[]` + `agent_runs`/`rag_retrievals` | 연결 근거 목록을 `service_links` 기준으로 표시 |
| 연계 진행 상태 없음 | `service_links.status`(제안함→신청함→이용 시작/이용 안 함) + `PATCH /service-links/{id}` | 케이스 화면에 연계 진행 관리 UI 추가 |
| 케이스 종결 없음 | `PATCH /cases/{id} {status:"closed", outcome}` | 종결 버튼·사유 선택 추가(대기 중 연계 건 경고) |
| 보호자에게 상담 내용 비노출 | 동일(상담 원문 비노출) + `GET /me/services`로 제안 지원만 노출 | 보호자 화면에 “제안받은 지원” 섹션 추가 |

## 10. 알림 기능

- **현재 프론트/데모 백엔드**
  - `notifications` 테이블(account_id, case_id, kind, message, dedupe_key, created_at, read_at). 생성 시점: 보호자 응답 도착(`guardian_response`), 복지사 인계(`handoff`), 낙상 보호자 확인(`fall_check`), 낙상 인계(`fall_handoff`), 어르신 도움 요청.
  - 프론트: 복지사 상단 종 아이콘 드롭다운(`/api/dashboard`의 `notifications`), 보호자 화면 알림 목록(`/api/guardian/summary`의 `notifications`), 어르신 최근 응답. **읽음 처리 API·Web Push 없음.**
- **v3 설계**
  - `GET /notifications` → `{items:[{id, kind, title, body, case_id, created_at, read_at}], unread}`. `kind`: `checkin_request`, `checkin_answer`, `checkin_no_answer`, `checkin_late`, `case_escalated`. 5초 polling.
  - `POST /notifications/read {ids:[...]}`.
  - Web Push: `GET /push/vapid-public-key`, `POST /push/subscribe {endpoint, keys:{p256dh, auth}}`, `DELETE /push/subscribe {endpoint}`. `notification_outbox`(재시도·동의 재확인·404/410 구독 제거), `guardian_alert` 미동의 시 전송 안 함.
  - 어르신 앱은 알림 목록 없이 `pending_checkin` 카드로 대체.
- **호환성**: **부분 재작성** (v3 B07 미구현).

| 현재 | v3 | 필요 조치 |
|---|---|---|
| `message` 단일 문자열 | `title` + `body` | 표시 구조 변경 |
| `kind`: `guardian_response`, `handoff`, `fall_check`, `fall_handoff` | `checkin_request`, `checkin_answer`, `checkin_no_answer`, `checkin_late`, `case_escalated` | kind 매핑·문구 교체. 낙상 알림은 v3에 없음 |
| 알림 목록만(읽음 처리 없음) | `unread` 카운트 + `POST /notifications/read` | 읽음 처리·배지 갱신 추가 |
| 데이터 출처: `/api/dashboard`, `/api/guardian/summary`에 포함 | 독립 `GET /notifications` 5초 polling | 알림 소스를 독립 API로 변경 |
| Web Push 없음 | VAPID 공개키·구독·해지·outbox | 서비스 워커·권한 요청 버튼·구독 등록 추가(HTTPS/홈 화면 설치 필요) |
| 어르신 알림 목록 없음 | 동일(카드로 대체) | 변경 없음 |
| 알림 문구에 위치·의료 정보 없음 | 동일 원칙 | 유지 |

---

## 11. v3에 없거나 추가 확인이 필요한 기능 (현재 프론트 기준)

| 현재 기능 | v3 상태 | 제안 |
|---|---|---|
| 가상 낙상 의심 시연(`/worker/fall`, `fall-events/*`, 15/20초 타이머, 접수·완료·초기화) | **대응 없음** | v3 연동 후에도 시연용으로 유지할지 결정. 유지 시 별도 시연 API/로컬 데모 레이어 필요. v3 정식 흐름은 `posture`/`no_motion` 모의 입력 + 자동 보호자 checkin(30초) → `escalated` |
| 걷기/서기 ML 4모델 비교(`ml_models`, `model_agreement`, `model_rule`) | **대응 없음** | v3는 개인 학습 이탈(`deviation`)·규칙·통계 기반. 실시간 AI 분석 화면에서 모델 비교표 제거 또는 별도 시연 모듈로 분리 |
| 가속도·각속도 시계열 그래프(`imu_series`) | **대응 없음**(`/live`는 FSR만) | v3 `/live`에 IMU 최근 샘플 추가 요청 또는 그래프 제거 |
| 이상 탐지 상세(Z·d·S, signals/device_events/history) | **대응 없음** | `score` 근거·`trend`·`change_date`·`daily.valid`/`missing_reason`·`cases.reasons`로 대체. 원시 통계가 필요하면 v3 상세 API 요청 |
| 보행 추이 7/28일 전용 API | **대응 없음** | `GET /elders` + 대상자별 `metrics/daily` 조합으로 프론트에서 구성 |
| 보호자 화면 걸음 수·평소 비교 | **정책상 비노출** | “최근 활동 한 줄”로 축소 |
| 보호자 응답 `decline_sharing` | 동의 철회 API로 이동 | `PUT /elders/{id}/consent` 연동 |
| 복지사 `confirm`(보호자 응답 확인) 단계 | **대응 없음** | 제거 |
| 상담 버전 이력 | **대응 없음** | `consults[]` 목록으로 대체 |
| `welfare-evidence`(lookup_id 연결) | **대응 없음** | 상담 `services[]`·`service_links`로 대체 |
| 공개 재생 일시정지·재개 | **대응 없음**(start/stop만) | UI 버튼 조정 |
| 동별 위험도 지도·날씨 특보·동의 관리·하루 압축·보호자 신청 요청 | v3에 있음, 현재 프론트에 없음 | v3 연동 시 추가 구현 |
| `admin` 시연 관리 화면 | v3에 있음, 현재 프론트는 복지사 메뉴에 통합 | `/admin` 분리 |

## 12. 권장 연동 전략

1. **어댑터 계층 우선**: `static/js/core.js`의 `HY.api` 앞에 v3 어댑터(`/api/v1` 경로·Bearer 토큰·오류 형식·`{items}` 언랩·역할/ID/출처 매핑)를 두고, 화면 코드는 기존 도메인 모델을 유지하는 방식이 변경 범위를 가장 줄입니다. 다만 §0의 구조적 차이(대상자 조회·실시간·복지 추천·상담)는 어댑터만으로 부족하므로 화면별 데이터 매핑을 함께 수정해야 합니다.
2. **단계별 전환 순서 제안**
   - 1단계: 인증·권한·대상자 목록/상세 조회(B01·B02) — 로그인 화면, `HY.api`, 복지사 오늘/보호자/어르신 기본 화면.
   - 2단계: 어르신 상태 보고·SOS·안부 확인(B03) — `POST /me/reports`, `/checkins`, `/me/today`, `/me/elders`. 이때 일반 상태는 확인 시트 없이 기록, 긴급만 확인 시트 유지.
   - 3단계: 보행 분석·실시간(B05) — `metrics/daily|hourly`, `score`, `live`, `gait-profile`, `heatmap`. ML 4모델 화면 정리.
   - 4단계: 복지 추천·상담·연계(B06·B04) — `/agent/ask`, `consults`, `service_links`, `/me/services`.
   - 5단계: 재생·알림·Push·시연 관리(B07) — `/replay/*`, `/notifications`, `/push/*`, `/demo/*`, `admin` 화면.
3. **v3 백엔드 측 확인 요청 사항**
   - `POST /me/reports`·`/checkins`·`/cases`·`/consults`·`/agent/ask`·`/notifications`·`/replay/*`의 실제 구현·테스트 완료 시점과 최종 응답 스키마(현재 문서와 코드가 개발 중).
   - `/live`의 IMU 시계열 제공 여부(가속도·각속도 그래프 유지 가능 여부).
   - 낙상 의심 시연(가상 이벤트)을 v3 범위에 포함할지 여부.
   - `GET /elders/{id}/metrics/daily`의 `baseline.metrics`·`gait_changed` 등 12-18 추가 필드의 구현 여부.
   - `web/`(v3 패키지 내 React 시험판)과 우리 `static/` 중 최종 프론트를 무엇으로 할지(현재 v3 문서는 `web/dist` 정적 제공을 전제).
4. **하지 않은 것**: v3 서버 기동·DB 연결·API 호출·프론트 코드 수정은 수행하지 않았습니다. 기존 데모 환경(`app/`, SQLite, `static/`)은 그대로 동작합니다.

---

## 13. 2026-12-19 v3 연동 웹 구현 현황 (업데이트)

> 0~12절은 분석 당시 스냅샷입니다. 실제 구현·검증 결과는 이 절과 `V3_WEB_GUIDE.md`를 기준으로 봅니다.

### 13-1. v3 백엔드 현재 상태 (실제 호출로 확인)

- **실행 환경**: 로컬 PostgreSQL 17(`v3_runtime/pgdata`, 55440, DB `hyojasin_v3`, 스키마 `care_app`) + v3 FastAPI(8101) + v3 웹 프록시(8100). 기존 데모(8000, SQLite)는 그대로 유지.
- **적용 마이그레이션**: `001_init.sql`, `002_workflow.sql`, `003_rag.sql`, `004_recommendation_workflow.sql` (추천 항목·검토 이력·보호자 신청·위치 동의 테이블 추가).
- **실제 응답 확인 라우트**:
  - 인증·대상자: `POST /auth/login`, `GET /me`, `GET /elders`, `GET /elders/{id}`, `GET /map/risk`, `GET /me/today`, `GET /me/elders`.
  - 실시간 수신: `GET /elders/{id}/live`(worker·admin), `POST /ingest/batch`(기기 키 인증, 프론트에서는 호출하지 않음). 현재 9번 시연자는 `received_at:null`(미수신), `L/R:null`, `source:"slipper"`, `deviation:null`.
  - 공공데이터: `GET /welfare/services`(50건, `cache:live`), `GET /welfare/services/{id}`(원문 상세), `GET /places/nearby?elder_id=1`(51건, `cache:sample`, 거리 미제공), `GET /weather/alerts`(0건, `cache:live`).
  - 위치: `PUT /elders/{id}/location-consent`, `POST /elders/{id}/location`, `GET /elders/{id}/location`, `DELETE /elders/{id}/location` — `elder`(본인)·`admin`만 허용, `worker`·`guardian` 403. 좌표는 응답에 포함되지 않음.
  - 추천·신청(라우트 존재, 현재 데이터 없음): `GET /cases/{case_id}/recommendations`(케이스 없어 404), `GET/POST /recommendations/{item_id}`, `POST /recommendations/{item_id}/review`, `GET/PATCH /service-requests/{id}`, `GET /me/recommendations`(보호자, 현재 `{"items":[]}`), `GET /me/recommendations/{item_id}`, `POST /me/recommendations/{item_id}/request`.
- **여전히 없는 기능**: 안부 확인(`/checkins`), 어르신 상태 보고(`/me/reports`), 케이스 목록·상세, 이상 징후 근거, 기기 관리·시연 초기화, 알림/푸시 연동. `server/README.md`는 아직 B01만 구현으로 적혀 있으나 실제 작업 트리는 그보다 진행되어 있음.

### 13-2. 프론트 구현 (`web_v3/` + `v3_web_server.py`)

- **구조**: `web_v3/index.html`, `styles.css`(기존 최종 디자인 복사), `v3.css`(v3 전용 보완), `js/{config,core,store,future,login,elder,guardian,worker,admin,app}.js`, `example-apply.html`. `v3_web_server.py`가 8100에서 정적 파일과 `/api/*` → 8101 프록시를 제공한다.
- **실서버 연결 화면**:
  - 로그인: 아이디·비밀번호 + 시연 계정 빠른 로그인, Bearer 토큰(보호자·어르신 localStorage / 복지사·관리자 sessionStorage).
  - 어르신: `/me/today`(걸음·출처·슬리퍼 상태·미수신 사유) + 위치 동의·전송·철회(`/elders/{id}/location*`). 안부 응답·긴급 도움은 “준비 중”.
  - 보호자: `/me/elders`(연결 어르신) + 예시 모드 승인 서비스·알림·상세·신청 도움 요청.
  - 복지사: `/elders`, `/map/risk`, `/elders/{id}`, `/elders/{id}/live`, `/places/nearby`, `/welfare/services`(+원문 상세), `/weather/alerts` + 예시 모드 AI 추천 검토·승인·요청 확인·시연 도구.
  - 관리자: `/elders`, `/elders/{id}`, `/elders/{id}/location`, `/elders/{id}/live` + 예시 상태 초기화. `/map/risk`는 호출하지 않음(403).
- **예시 모드(독립)**: `web_v3/js/store.js`가 `localStorage` + `BroadcastChannel`/`storage` 이벤트로 같은 브라우저 탭/창끼리 추천·승인·알림·신청 도움 요청을 공유한다. 상단에 `예시 데이터이며 실제 신청이나 알림 전송은 이루어지지 않습니다`를 표시한다. 실제 서버 오류 시 예시 결과로 자동 전환하지 않는다.
- **AI 추천 검토 흐름**: 1차 판단 5종(추천 필요/추천 불필요/데이터 확인 필요/판단 보류/분석 실패), 데이터 품질 분리, 보행 근거 그래프·제외 값·좌우 미측정·압력 포화, 후보별 승인/보류/반려·사유·보호자 안내/내부 메모 분리, `선택한 서비스 N개 승인·전달`, 승인 전 확인 모달, 저장 실패/알림 실패 분리 및 재전송, 중복 방지, 최신 버전·동시 처리 충돌 시 재확인, 검토 이력, 자동 갱신 중 초안·펼침·초점 유지.
- **보호자 노출 규칙**: 최신 버전·활성 승인·공유 동의를 모두 통과한 서비스만 목록·알림·상세·신청에 표시. 미승인 후보·보류·반려 사유·내부 메모·보행 수치·점수·좌표·상담 원문은 템플릿에 포함하지 않음. 오래된 알림·신청 직전 상태 변경 시 차단, 승인 정보 조회 실패 시 이전 화면 서비스 비노출.
- **신청 방법 3종**: 온라인(예시 신청 페이지가 실제 열렸을 때만 “신청 페이지를 열었어요”), 앱 접수(기관 접수 결과 확인 전에는 “기관 접수 결과 확인 대기”, 접수 완료 표시 안 함), 방문·상담(신청 도움 요청 1회, 실패 시 입력 유지·재시도).

### 13-3. 검증 요약

- 기존 데모: `static/`·`app/`·`data/presentation.db` 미수정, 8000 포트 200, `.venv/bin/python -m pytest tests -q` **142 passed**.
- v3 웹 Playwright 검증(JS 오류 0건): 메인 흐름 29/29, 시나리오 B~G 26/26, 실패 주입·신청 방법 36/36, 동시 승인·새 버전·공유 철회·저장소 오류·초안 유지 28/28, 실서버 7계정·위치·공공데이터 40/40, 반응형(360/390/768/1280/1440) 122/122, API 권한 24/24.
- 스크린샷: `v3_runtime/screenshots/` (검토 전후, 보호자 승인 전후, 신청 도움 요청·복지사 확인, 실패·시나리오·실서버·반응형).
- 상세 실행 방법·계정·시연 순서·백엔드 요구사항·프론트 숨김 vs 서버 차단 결과: `V3_WEB_GUIDE.md`.

---

## 14. 최종 실서버 연동 업데이트 (2026-12-19, 발표 준비)

> 13절의 예시 모드 설명은 이 절로 대체됩니다. 최종 화면은 실행 중인 v3 서버의 실제 API에 연결됩니다.

### 14-1. 실행 서버에서 확인한 실제 기능

- 인증·대상자: `POST /auth/login`, `GET /me`, `/elders`, `/elders/{id}`, `/map/risk`, `/me/today`, `/me/elders`.
- 분석·케이스: `GET /cases`, `GET /cases/{id}`, `GET /elders/{id}/score`, `/elders/{id}/metrics/daily`, `/elders/{id}/metrics/hourly`, `/elders/{id}/gait-profile`, `GET /elders/{id}/live`.
  - 어르신 B(2): 케이스 #6(`sudden_drop`, `escalated`), 돌봄 필요도 `score_range 50~65`(일부 정보 부족, 확인 필요: `welfare_gap`, `stride_length`), 일별 활동 평소 4,000 → 최근 1,875걸음(-53.1%, `change_date 2026-12-18`, `source virtual`).
  - 시연자(9): `/live` `received_at:null` → 미수신, 압력 L/R null, `deviation:null`, 자이로 시계열 없음.
- 추천·승인·신청: `GET /cases/{id}/recommendations`(케이스 #6: 서비스 4개 + 주변 시설 10개), `GET /recommendations/{id}`, `POST /recommendations/{id}/review`, `GET /service-requests/{id}`, `PATCH /service-requests/{id}`, `GET /me/recommendations`, `GET /me/recommendations/{id}`, `POST /me/recommendations/{id}/request`.
  - 추천 항목은 서버가 생성한 최신 실행(revision)을 그대로 조회하며, 프론트에 서비스 ID를 고정하지 않는다.
  - `quotes`(공공데이터 원문 인용)와 `reason`(AI 작성 설명)을 구분해 표시하고, 원문 근거는 접지 않고 항상 노출한다.
  - `group=excluded`·`data_confidence.level != high`·서비스 원문 인용 없음은 승인 버튼을 비활성화하고 사유를 표시한다(서버도 409로 차단).
- 어르신 보고: `POST /me/reports {kind}` — `ok/sick/no_meal/no_sleep/lonely/hospital/sos`. `sos`는 케이스 생성·미해결 이관, 60초 중복 방지.
- 위치·공공데이터: `/elders/{id}/location*`, `/welfare/services`, `/welfare/services/{id}`, `/places/nearby`, `/weather/alerts`.

### 14-2. 화면 반영

- **복지사**: 우선 확인 대상자 정렬(긴급·미해결 이관 → 자동 안부 확인 필요 → 확정 점수 높은 순 → 부분 점수 상한 높은 순 → 기준선 형성 중·수집 확인 필요), 대상자 상세(돌봄 필요도 확정/가능 범위·확인 항목, 활동 변화 그래프, 보행 안정성, 실시간 센서 미수신/압력, AI 추천 연계), 케이스 상세, AI 추천 검토(실서버 승인/보류/반려·확인 모달·최신 상태 재확인·신청 도움 요청 확인·진행 상태 변경), 시연 도구.
- **보호자**: `/me/elders` 현재 상태, `/me/recommendations` 승인된 서비스만 표시, 앱 안 알림(승인 결과 기준·읽음 로컬), 상세(이용 조건 확인 필요·담당자 안내·공공데이터 원문·공식 신청 링크·신청 도움 요청·진행 상태), 다른 보호자 직접 접근 차단.
- **어르신**: `/me/today` 현재 상태·슬리퍼 연결·오늘 걸음, `/me/reports` 오늘의 상태 선택 6종·긴급 도움 요청(확인 모달), 위치 동의/전송/철회. 안부 확인 응답은 준비 중.
- **관리자**: 대상자·위치 메타·실시간 수신·케이스 읽기 전용, 시연 초기화 안내. `/map/risk`·`/cases/{id}/recommendations`는 관리자 403이라 호출하지 않음.

### 14-3. 검증 (발표용 DB 보존)

- 발표용 DB(`hyojasin_v3`)는 승인 전 상태 유지: `recommendation_review_events=0`, `guardian_service_requests=0`, 케이스 6 추천 14개 전부 `pending`, `elder_reports=0`, `cases=1`, `agent_runs=1`, `recommendation_items=14`.
- 검증용 사본 DB(`hyojasin_v3_verify`) + 8111 백엔드 + 8110 웹에서 `v3_runtime/verify/` 스크립트 실행: **202/202 통과, 실패 0, JS 오류 0**.
  - `verify_real_flow.py` 51/51: 최신 추천 동적 조회 → 승인 1·보류 1·반려 2 → 보호자1 승인 1개만 노출 → 공식 신청 링크(외부 요청 차단, URL 확인) → 신청 도움 요청 → 복지사 요청 확인·`application_in_progress`·`institution_confirmed` → 보호자 반영 → 다른 보호자 차단.
  - `verify_responsive.py` 114/114: 360/390/768/1280/1440px.
  - `verify_other_screens.py` 28/28: 시연자 9번 미수신·압력 미수신·자이로 미제공·도구·어르신·관리자·보호자 최종.
  - 어르신 상태·긴급 보고 9/9: `sick` 확인 모달, `ok` 즉시 기록, `sos` 확인 모달·케이스 생성.
- 검증 결과 원문: `v3_runtime/verify/last_results.txt`. 스크린샷: `v3_runtime/screenshots/final_*.png`.
- 발표 전 초기화: `./v3_runtime/reset_demo_state.sh` (케이스 6 검토 이력·요청만 삭제, 추천 pending). 검증 사본 초기화: `DEMO_DB_NAME=hyojasin_v3_verify ./v3_runtime/reset_demo_state.sh`.

### 14-4. 남은 백엔드 요청 사항

1. `/me/recommendations`에 `elder_id`/`elder_alias` 추가(다수 어르신 연결 보호자의 대상자 구분).
2. `/live`에 자이로 시계열 추가(현재 미제공).
3. 추천 일괄 승인·낙관적 잠금(`version`/`If-Match`)·전체 검토 이력 조회 API.
4. 보호자 신청 도움 요청 메모 저장(현재 요청 본문 없음).
5. 안부 확인 응답(`/checkins`), 상담 저장·조회, 알림/읽음/푸시, 기기 관리·시연 초기화 API.
