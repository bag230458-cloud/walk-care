# 추천 검토·보호자 신청·위치 동의 연동 요구사항

## 1. 작업 범위 충돌 점검

- 기존 `001_init.sql`~`003_rag.sql`, `server/app/core/**`, `server/app/main.py`, `server/app/auth/**`, `server/app/seed.py`, `web/`, `ml/`는 수정하지 않았다. 이미 적용된 마이그레이션 이력과 체크섬을 보존하고, **새 마이그레이션 `004_recommendation_workflow.sql`, `005_recommendation_guards.sql`만 추가**한다.
- `005_recommendation_guards.sql`은 테이블을 추가하지 않고 기존 004 트리거·함수를 교체해 승인/신청 가드를 강화한다. 적용 후 `schema_migrations`는 5개, 업무 테이블은 37개다.
- 새 백엔드 모듈은 `server/app/recommendations/**`, `server/app/locations/**`이며 `main.py`의 자동 라우터 발견으로 등록된다.
- B06 소유 코드에서 연동을 위해 최소 수정한 위치:
  - `server/app/agent/service.py`: `agent_ask()` 저장 직후 `recommendations.service.sync_run_items(conn, run_id)` 호출, `reclassify()`는 새 revision으로 추천 항목 생성.
  - `server/app/welfare/router.py`: `/places/nearby?elder_id=`에서 유효한 위치 동의 스냅샷이 있으면 서버 내부 좌표로 거리 계산.
- B04의 기존 `service_links`/`/me/services`와 역할이 겹칠 수 있다. 이번 작업은 기존 `service_links`를 변경하지 않고 별도 `recommendation_items`·`guardian_service_requests`를 추가했다. 프론트의 "승인된 추천 서비스 조회·신청"은 새 `/me/recommendations` 경로를 사용하고, B04 상담 연계는 기존 `service_links`를 유지하거나 후속 작업에서 `recommendation_item_id`로 연결한다.
- B07의 `PUT /elders/{id}/consent`를 구현할 때 `scope: "location"`을 허용하고 `locations.service.set_location_consent`와 같은 동작(동의 이력 + 철회 시 위치 삭제)을 사용해야 한다.

## 2. 데이터베이스 변경 (`004_recommendation_workflow.sql`)

- `consents.scope` CHECK에 `location` 추가(기존 동의 이력 보존).
- `recommendation_items`: AI 실행별·revision별 추천 스냅샷.
  - 필수 관리 항목: `elder_id`, `case_id`, `agent_run_id`, `recommendation_revision`, `recommendation_version`, `generated_at`, `data_confidence`, `activity_changes`, `necessity`, 서비스/장소 식별자·이름·이유·요약·원문 자격·신청·문의·링크·그룹, `cited_from`, `evidence`, `snapshot`, `review_status`.
  - `evidence`는 해당 추천 서비스 `service_id`와 일치하는 검색 청크만 저장한다(다른 서비스 근거 혼입 금지).
  - `UNIQUE` 부분 인덱스로 같은 실행/revision 내 서비스·장소 중복 항목 차단.
- `recommendation_review_events`: 승인/보류/반려 이력(추가 전용). 트리거가 `recommendation_review_events.reviewer_id`가 `worker`인지 검증하고 `recommendation_items.review_status`를 최신 결정으로 갱신. 승인은 `guardian_message` 필수. `UPDATE/DELETE` 트리거로 이력 변조 차단.
- `guardian_service_requests`: 승인된 추천 1건당 보호자 신청 도움 1건(`recommendation_item_id UNIQUE`).
  - 상태: `help_requested` → `application_in_progress` → `institution_confirmed` → `service_started`.
  - 각 단계 시각 컬럼(`help_requested_at`, `application_started_at`, `institution_confirmed_at`, `service_started_at`)과 선형 전이 CHECK.
  - INSERT/UPDATE 트리거가 승인 상태·최신 승인 이력·대상자/케이스 일치·보호자 연결·`guardian_alert` 최신 동의를 DB에서 재검증한다.
- `guardian_service_request_events`: 단계 이력(추가 전용). 요청 INSERT/상태 UPDATE 시 트리거가 자동 기록하며 `UPDATE/DELETE` 차단.
- `elder_locations`: 위치 동의 스냅샷(`lat`, `lng`, `accuracy_m`, `source='phone'`, `consent_id`, `captured_at`, `expires_at`).
  - INSERT/UPDATE 트리거가 같은 대상자·`scope='location'`·`granted=true` 동의를 확인.
  - `consents`에 `location` 철회(false)가 INSERT되면 해당 대상자의 위치 행을 자동 삭제.
- 신규 테이블 5개(업무 테이블 32→37), `updated_at` 공통 트리거 대상은 기존 20개 그대로 유지한다.

### 2-1. `005_recommendation_guards.sql` 추가 가드 (2026-12-19)

- `agent_runs.recommendation_current_revision` 컬럼 추가(기존 실행은 저장된 추천의 최대 revision으로 백필). 서버의 현재 추천/보호자 노출·신청 가능 여부와 DB 트리거가 같은 기준을 쓰도록 맞췄다.
- `recommendation_review_events` 승인 가드:
  - `group_name='excluded'`인 추천은 API 409 + DB CheckViolation으로 승인 차단.
  - `data_confidence->>'level'`이 `high`가 아니면 API 409 + DB CheckViolation으로 승인 차단. 보류/반려는 계속 허용.
- `guardian_service_requests` 가드:
  - 승인 상태·최신 검토 이력 `approved`·`excluded` 아님·`data_confidence.level='high'`·현재 실행의 현재 revision·보호자 연결·최신 `guardian_alert` 동의를 모두 만족해야 생성/갱신 가능.
  - 새 분석에서 후보가 없거나 품질이 낮아 현재 revision에 항목이 없으면 이전 승인은 이력으로만 남고 보호자 조회·신청·복지사 요청 진행 모두 차단된다.
- 기존 상담 연계(`service_links`)와 새 추천 신청(`guardian_service_requests`) 사이의 중복 차단:
  - 같은 대상자에게 같은 서비스(`source+service_id`) 또는 같은 장소(`place_id`)가 `service_links`에 이미 신청됨(`requested_at` 있음 또는 `status in ('applied','linked')`)이면 추천 신청 API 409 + DB 가드.
  - 반대로 추천 신청이 있으면 같은 서비스/장소의 `service_links` 신청 저장을 DB 트리거가 차단. 미신청 `proposed` 연계는 허용.
  - 상담 신청과 추천 신청을 서로 다른 테이블에서 동시에 허용하지 않는다(이력 테이블 자체는 각각 보존).

## 3. 추천 검토 API (worker)

- `GET /api/v1/cases/{case_id}/recommendations`
  - 담당 복지사만 조회 가능(다른 담당자 403, 없는 케이스 404).
  - 최신 `agent_run`의 최신 `recommendation_revision` 항목 목록. 각 항목은 `id, recommendation_version, generated_at, elder_id, kind, source, service_id, place_id, name, reason, summary, group, group_reason, eligibility, apply, contact, link, usage, data_confidence, activity_changes, necessity, evidence, cited_from, review_status, review, request`.
- `GET /api/v1/recommendations/{item_id}` — 담당 복지사 상세.
- `POST /api/v1/recommendations/{item_id}/review`
  - body: `{action: "approved"|"held"|"rejected", reason: "...", guardian_message: "..."}`
  - `reason` 필수, `approved`일 때 `guardian_message` 필수.
  - 응답: 갱신된 항목과 최신 `review {id, action, reviewer_id, reviewed_at, reason, guardian_message}`.
  - 같은 항목을 다시 검토하면 새 이벤트가追加되고 이전 이벤트는 보존된다.
- `GET /api/v1/service-requests/{request_id}` — 담당 복지사가 요청 상태+`history` 조회.
- `PATCH /api/v1/service-requests/{request_id}`
  - body: `{status: "application_in_progress"|"institution_confirmed"|"service_started", note?: "..."}`
  - 허용된 다음 단계만 가능, 그 외 409. 단계별 시각과 자동 이력 저장.
- 새 추천 실행(`POST /agent/ask`) 또는 `reclassify`가 만들어지면 새 `recommendation_items`는 항상 `review_status='pending'`이다. 이전 실행/revision의 승인·보류·반려와 이력은 그대로 보존되며 새 항목에 복사되지 않는다.

## 4. 보호자 API (guardian)

- `GET /api/v1/me/recommendations`
  - 연결된 보호자이고 최신 `guardian_alert` 동의가 있는 대상자만.
  - 해당 대상자의 최신 추천 실행·최신 revision 중 **최신 검토 이력이 승인인 항목만** 반환한다.
  - 반환 필드: `id, recommendation_version, generated_at, kind, source, service_id, place_id, name, summary, eligibility, apply, contact, link, facility_group, subtype, distance_m, extra, cited_from, guardian_message, reviewed_at, request`.
  - `evidence`, `necessity`, `data_confidence`, 내부 판단 사유는 보호자 응답에 넣지 않는다.
- `GET /api/v1/me/recommendations/{item_id}` — 승인·현재 추천·연결·동의 모두 아니면 403/404.
- `POST /api/v1/me/recommendations/{item_id}/request`
  - 승인된 현재 추천에 대해서만 `help_requested` 생성. 중복/동시 요청은 1건 성공, 나머지 409 `CONFLICT`.
  - 실제 기관 신청·외부 연락은 수행하지 않는다(화면 안 요청 단계만 기록).

## 5. 위치 동의·인근 시설 검색 API

- `PUT /api/v1/elders/{id}/location-consent` (`elder` 본인 또는 `admin`) body `{granted: bool}` → `{gait, guardian_alert, location}`.
  - `false`로 철회하면 서버 서비스와 DB 트리거가 저장 위치를 삭제한다.
- `POST /api/v1/elders/{id}/location` (`elder` 본인 또는 `admin`) body `{lat, lng, accuracy_m?, captured_at?}`.
  - 위치 동의가 없으면 403. 좌표 범위·미래 수집 시각·만료된 수집 시각을 검증한다.
  - 응답은 `{ok, source, accuracy_m, captured_at, expires_at}`만 포함하고 좌표를 되돌려 주지 않는다.
  - TTL 기본 1800초(`LOCATION_TTL_S`), 유효 정확도 최대 200m(`LOCATION_MAX_ACCURACY_M`).
- `GET /api/v1/elders/{id}/location` — 동의 여부·유효 위치 존재·수집/만료 시각·정확도만 반환(좌표 미반환).
- `DELETE /api/v1/elders/{id}/location` — 저장 위치 삭제(동의는 유지).
- `GET /api/v1/places/nearby?elder_id=...` (`worker`, `admin`) — 유효한 위치 동의 스냅샷이 있으면 그 좌표로 서버에서 거리 계산, 없으면 기존 `elders.lat/lng`(동 중심)로 폴백. 정확한 개인 좌표는 응답·RAG·LLM·로그에 넣지 않는다.
- 외부 생성형 AI에는 위치 대신 기존처럼 동 이름/가명/나이대만 전달한다.

## 6. 프론트엔드 연동 요구사항

### 복지사 화면
1. 케이스 화면에서 `GET /cases/{id}/recommendations`로 최신 추천 목록과 `review_status`·`review`·`request`를 표시한다.
2. 각 추천 서비스 카드에서 승인/보류/반려 버튼을 제공하고, 판단 사유 입력을 필수로 한다. 승인 시 "보호자에게 전달할 안내 내용" 입력을 필수로 하고 전송 전 확인 모달을 둔다.
3. 검토 이력 타임라인(검토자, 시각, 결정, 사유, 안내 내용)을 표시한다. 새 추천이 생성돼도 과거 검토 이력은 별도로 보존되어야 하며, 새 추천 카드는 모두 `pending`으로 보인다.
4. `request.status`가 `help_requested`이면 "보호자가 신청 도움을 요청함" 배지를 표시하고, `application_in_progress`/`institution_confirmed`/`service_started` 단계 버튼과 처리 메모를 제공한다.
5. `PATCH /service-requests/{id}` 성공 후 응답의 `history`로 단계 이력과 처리 시각을 갱신 표시한다.

### 보호자 화면
1. `GET /me/recommendations`만 사용해 승인된 서비스 목록을 표시한다. 응답에 없는 추천을 별도 추정하거나 `service_links`를 직접 섞지 않는다.
2. 승인 항목 카드에 `guardian_message`, 서비스명, 지원 대상 원문(`eligibility`), 신청 방법·문의처·링크, 단계별 요청 상태를 표시한다.
3. "신청 도와주세요"는 `POST /me/recommendations/{id}/request` 1회만 전송하고, 버튼 비활성화·409 응답 시 이미 요청됨으로 표시한다.
4. `request.status` 네 단계를 "도움 요청 → 신청 진행 중 → 기관 접수 확인 → 이용 시작"으로 구분 표시한다. 단계명을 하나로 합치지 않는다.
5. 보호자는 위치 동의를 직접 변경하지 않는다(어르신/관리자 권한). 위치 기반 시설 거리는 서버가 계산한 `distance_m`만 표시한다.

### 어르신/위치 화면
1. 위치 동의는 명시적 버튼을 누른 뒤에만 브라우저 권한을 요청하고, 동의 철회 버튼과 수집 목적·보관 시간을 안내한다.
2. 위치 권한 거부/만료/철회 시 동 중심 기반 검색으로 자동 폴백되며 정확한 위치를 화면에 노출하지 않는다.
3. `POST /elders/{id}/location` 응답에 좌표가 없으므로 프론트는 응답 좌표를 기대하지 않는다.

## 7. 다른 백엔드 세션 연동 요구사항

- **B03**: `POST /agent/ask` 성공 후 별도 호출 없이 `recommendation_items`가 생성된다. 새 케이스/사건에서 자동 추천을 호출하려면 `agent.service.agent_ask(conn, worker_user, case_id)`를 케이스 커밋 후 호출한다. `sos`/안부/마감/이관은 추천 승인·LLM과 독립적으로 먼저 커밋한다.
- **B05**: `daily_metrics.valid=true`, `care_scores.trend`, `baselines`가 먼저 저장되어야 분류·추천이 나온다. `collection_status`가 `stale`/`none`/`withdrawn`/`few_days`면 추천 항목이 생성되지 않거나 `blocked` 상태로 남는다.
- **B04**: 상담 `service_links`와 별개로 이 추천 항목의 승인/신청 상태를 혼동하지 않는다. 상담 저장 화면에서 승인된 추천을 참조하려면 후속으로 `recommendation_item_id` 연결 컬럼을 추가하는 별도 마이그레이션이 필요하다.
- **B07**: 동의 경로에서 `location` scope를 허용하고 `locations.service`와 동일한 철회·삭제 규칙을 적용한다. 알림/outbox는 기존 `notifications`/`notification_outbox` 계약을 그대로 사용하며 승인 전 보호자에게 추천 알림을 보내지 않는다. 관리자 초기화 시 신규 이력 테이블의 삭제 순서(자식 이력 → 요청 → 추천 항목)를 별도 합의한다.

## 8. 검증 명령
```bash
cd server
python -m pytest tests/test_database.py tests/test_workflow.py tests/test_agent.py -q
python -m compileall -q app
```
- 신규 테스트: `server/tests/test_workflow.py` — 3개 추천 승인/보류/반려, 보호자 승인 1개 노출, 미승인 조회/신청 차단(API+DB), 검토·단계 이력 보존/불변, 새 추천 비승계, 동시 보호자 요청 1건, 위치 동의·TTL·정확도·철회 삭제·주변 검색, 제외/저신뢰 승인 차단, 새 분석 결과 없음/품질 부족 시 이전 승인 숨김·진행 차단, 상담 `service_links`와 추천 신청 중복 차단.

## 9. 스마트폰 GPS·아두이노 세션 연동 정보

현재 `telescopefish-backend-v3/gps` 시험 서버는 SQLite에 자체 저장하며 `/api/v1/elders/{id}/consent`(scope=`location`), `/location/collection`, `/location`, `/gps/status`, `/gps/recommendation-context`를 제공한다. 신규 백엔드 v3와 연결할 때는 아래 계약으로 맞춘다.

| 동작 | 백엔드 v3 계약 | GPS 시험 서버에서 바꿀 점 / 주의 |
|---|---|---|
| 위치 동의/철회 | `PUT /api/v1/elders/{id}/location-consent` body `{granted: true|false}` (`elder` 본인 또는 `admin` 로그인) | 현재 `/elders/{id}/consent {scope:"location"}` 경로·본문을 이 경로로 교체. 철회 시 서버 서비스와 DB 트리거가 `elder_locations`를 즉시 삭제 |
| 위치 전송 | `POST /api/v1/elders/{id}/location` body `{lat, lng, accuracy_m?, captured_at?}` | `captured_at`은 시간대가 있는 ISO 8601 문자열 또는 생략(서버가 현재 KST 시각 사용). GPS 시험 서버의 epoch ms를 그대로 보내면 422이므로 ISO로 변환. `source`는 백엔드가 `phone`으로 저장 |
| 수집 중단 | 백엔드 전용 `/location/collection`은 없음 | 버튼은 프론트/GPS 로컬 상태로 전송만 멈춘다. 서버에 중단 상태를 남겨야 하면 별도 마이그레이션·엔드포인트 합의 필요 |
| 위치 메타 조회 | `GET /api/v1/elders/{id}/location` → `{consent, has_location, source, accuracy_m, captured_at, expires_at}` (좌표 없음) | `location_live_fresh_s`·나이/age·센서 연결 같은 시험 UI 파생값은 GPS 세션에서 로컬 계산하거나 후속 API로 합의. 백엔드 `has_location=true` 조건은 동의 + TTL(기본 1800초) + 정확도 200m 이하(`LOCATION_MAX_ACCURACY_M`). 정확도 200m 초과 행은 저장돼도 유효 위치로 쓰지 않음 |
| 위치 삭제 | `DELETE /api/v1/elders/{id}/location` | 동의 유지한 채 저장 위치만 삭제. 응답 `{deleted}` |
| 인근 시설 | `GET /api/v1/places/nearby?elder_id={id}&radius_m=...` (`worker`/`admin` 로그인) | GPS 시험 서버의 자체 샘플 거리 계산 대신 백엔드 응답 사용. 서버 내부에서 유효 위치를 계산에 쓰고 응답에는 개인 좌표를 넣지 않음. 유효 위치가 없으면 `elders.lat/lng` 동 중심 폴백 |
| 인증 | 백엔드 API는 세션 쿠키 필요(`POST /api/v1/auth/login`) | GPS 독립 시험 서버에는 로그인이 없다. 실제 시연 연결 시 어르신/관리자 로그인 세션으로 호출하거나, 기기 인증 프록시가 필요하면 별도 보안 설계 후 추가(현재 미구현) |
| 개인정보 | 좌표는 `elder_locations` 서버 내부에만 저장 | 좌표·정확한 위치를 RAG 청크, LLM 프롬프트, 로그, 주변시설 응답, GPS 상태 응답에 넣지 않는다. `captured_at`/`expires_at`/`accuracy_m` 메타만 전달 |

- Arduino/슬리퍼 수신(`POST /api/v1/ingest/batch`)은 백엔드 v3의 B05 수신 계약과 별개로 유지한다. GPS 시험 서버가 수신한 센서·위치 메타를 백엔드로 넘길 때 위치 원문 좌표가 아니라 `elder_id`·동의 상태·유효 위치 존재 여부·정확도·수집/만료 시각만 전달한다.
- `web_v3/js/elder.js`는 이미 `PUT /elders/{id}/location-consent`와 `GET/POST /elders/{id}/location`을 호출하므로 백엔드와 경로가 일치한다. 브라우저 Geolocation 정확도가 200m를 넘으면 전송은 되지만 유효 위치로 표시되지 않으므로 화면에서 `has_location`을 기준으로 안내한다.

## 10. 공공데이터 실연동 현황 (2026-12-19)

- 인증키는 `DATA_GO_KR_KEY` 환경변수로만 주입하고 코드·문서·로그·응답·DB에 기록하거나 출력하지 않는다. 실패 시 키 원문이 노출되지 않도록 `FetchFailure` 코드만 반환한다.
- 실호출 확인 결과와 반영한 수집기 수정:
  - 중앙부처 목록: `srchKeyCode=003` 없이 호출하면 `resultCode=10 INVALID_REQUEST_PARAMETER_ERROR`가 반환되어 `fetch.py`에 `srchKeyCode=003`을 추가했다. 실조회 130건, 상세 12건 성공.
  - 지자체 목록: 서울 중구 4건, 상세 4건 성공.
  - 무료급식소: 현 API는 영문 태그(`fcltyNm`, `rdnmadr`, `mlsvTime`, `latitude` 등)를 반환하고 `numOfRows>1000`을 거부하며 전체 1281건이 2페이지다. `fetch.py`를 페이지 순회·영문/구 한글 태그 동시 파싱으로 수정했다. 서울 중구 조건 1건은 `operCloseDate`가 2024년이라 `closed=true`로 저장되어 화면 목록에서 제외된다.
  - 기상특보: `resultCode=03 NO_DATA`(현재 특보 없음) 정상 처리, alerts 0건.
  - 복지시설(`sclWlfrFcltInfoInqirService1/getFcltListInfoInqire2`): `NO_OPENAPI_SERVICE_ERROR`(해당 서비스 없음/폐기, 400)가 반환되어 live 수집 불가. 기존 샘플 캐시(34건)를 보존하고 `cache_status.error='upstream'`으로 남긴다. 제공기관(`provider`)은 기존 설계대로 `use_command`.
  - 공통: HTTP 200이지만 `resultCode`가 오류인 XML을 성공으로 처리하지 않도록 `_check_xml_error`를 보강했다(성공 0/00/03/40 외 `upstream`).
- 실제 시연 DB에 `001`~`005` 적용 후 위 live 소스(`central`, `local`, `meal`, `weather`)를 갱신했다. `welfare_services` 134건, `places` 52건, `rag_documents` 252건, `rag_chunks` 255건이 생성됐으며 기존 계정·대상자·보호자 연결·동의·기기·접속 로그 행 수는 변하지 않았다.

## 11. 최신 시연 데이터·배포·8014 센서 브리지 (2026-12-19 05시대)

- 어르신 B 시연 데이터: `server/app/recommendations/DEMO_ELDER_B.md` — `case_id=6`, `agent_run_id=6`, 승인 대기 11개(검토 가능 서비스 3개: item 117 `WLF00001155`, 118 `WLF00006237`, 119 `WLF00005567`; 제외 116 `WLF00003191`; 시설 7개 120~126). 모두 `pending`, 보호자 노출 0. `POST /agent/ask`를 케이스 6에 호출하면 새 실행이 생기므로 발표 중 호출 금지.
- 8014 ↔ 8101 센서 브리지: `server/app/ingest/BRIDGE.md` — 8014 SQLite `batches`를 8101 job이 1초마다 읽어 v3 ingest(기기·동의·중복·페어링 검증)로 전달. 8014 화면은 그대로 유지. 실기기 수신 0건, 합성 격리 E2E만 통과.
- 배포 준비: `server/app/recommendations/DEPLOYMENT_V3.md` — Render/Supabase 구성, 환경변수 이름, 마이그레이션·시드 순서, 005 이전 롤백, 제외 파일·공개 금지 항목.
