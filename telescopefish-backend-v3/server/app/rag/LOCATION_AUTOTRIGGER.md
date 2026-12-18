# 스마트폰 동의 위치 기반 주변 시설 추천 · 자동 추천 연동 조건

이 문서는 B06 RAG 추천 위에 추가로 필요한 설계·연동 조건이다. 기존 B01 마이그레이션·공통 라우터·프론트엔드·학습 모델은 이번 독립 검증에서 수정하지 않았다.

## 1. 스마트폰 동의 위치 정보 활용

### 1-1. 현재 설계와 차이
- 현재 `elders.lat/lng`는 **동 중심 좌표**이며 개인 위치가 아니다. `GET /places/nearby?elder_id=`는 이 동 중심 좌표로 서버에서 거리만 계산한다.
- `consents.scope` CHECK는 현재 `gait`, `guardian_alert`만 허용한다. 위치 동의를 추가하려면 **별도 후속 마이그레이션**이 필요하다(기존 `001_init.sql`을 수정하지 말고 `004_location_consent.sql` 등으로 추가).
- 스마트폰 위치는 외부 생성형 AI·RAG 문서·검색 query·로그에 넣지 않는다. LLM에는 기존처럼 가명·나이대·동 이름만 전달하고, 시설 거리 계산은 서버가 한다.

### 1-2. 필요한 DB 변경(후속 마이그레이션 제안)
1. `consents.scope` CHECK에 `'location'` 추가. 위치 동의도 `(changed_at DESC, id DESC)` 최신 행으로 판정하고 철회 이력을 남긴다.
2. 위치 스냅샷 테이블 예시:
   ```sql
   CREATE TABLE elder_locations (
       id bigserial PRIMARY KEY,
       elder_id integer NOT NULL REFERENCES elders(id),
       lat numeric(9,6) NOT NULL,
       lng numeric(9,6) NOT NULL,
       accuracy_m integer CHECK (accuracy_m IS NULL OR accuracy_m >= 0),
       source text NOT NULL CHECK (source IN ('phone')),
       consent_id integer NOT NULL REFERENCES consents(id),
       captured_at timestamptz NOT NULL,
       expires_at timestamptz NOT NULL,
       created_at timestamptz NOT NULL DEFAULT now()
   );
   ```
   - 동의가 유효한 최신 스냅샷만 사용하고, `expires_at`이 지나면 무시·삭제한다(권장 TTL: 예시 15~30분, 운영 정책으로 확정).
   - 개인 위치는 지도·목록 응답에 반환하지 않는다. `places/nearby`는 시설의 공개 좌표·거리만 반환한다.
   - 위치 테이블은 `updated_at` 대상이 아니며 추가 기록 방식으로 둔다. 접근·조회는 `access_logs`에 남긴다(좌표 원문은 로그에 쓰지 않음).

### 1-3. 필요한 API·동의 흐름(후속 작업)
- `PUT /api/v1/elders/{id}/consent`에서 `scope: "location"`을 추가 허용한다(현재 B07 소유 동의 경로 확장 필요).
- 스마트폰에서 **명시적 버튼 클릭 후에만** 브라우저 Geolocation 권한을 요청한다. 백그라운드 추적·자동 수집은 하지 않는다.
- 예시 전송 API: `POST /api/v1/elders/{id}/location` (`elder` 본인 또는 연결된 보호자/직원? 역할 정책 확정 필요) body `{lat, lng, accuracy_m, captured_at}`. 서버는 최신 `location` 동의와 `accuracy_m` 한도(예: 100m 이하)를 확인하고 저장 후 `{ok: true}`만 반환한다. 좌표를 응답·로그에 다시 쓰지 않는다.
- `GET /api/v1/places/nearby?elder_id=`: 유효한 위치 동의+신선한 위치 스냅샷이 있으면 그 좌표로 서버 내부 거리 계산, 없으면 기존 동 중심 좌표로 폴백한다. 응답에 위치 기준을 구분하는 `location_basis: "consented_location" | "dong_center" | "none"` 같은 명시 필드가 필요하면 API 명세 변경으로 먼저 합의한다(현재 구현은 기존 명세 유지).
- GPS 오차가 크거나 권한 거부·철회 시 자동으로 동 중심 기준으로 폴백하고, "내 위치 사용 불가"를 앱 내에서만 안내한다. 실제 개인 위치를 지도 타일·LLM·RAG에 넣지 않는다.
- 위치 동의 철회 시: 새 수신 중단, 저장 스냅샷 즉시 무효화/삭제, 추천·알림은 기존 동 중심 기준으로만 동작.

## 2. 아두이노 이상 징후 → 자동 추천 연동 조건

### 2-1. 트리거가 되는 "유의미한 상태 변화" (B05/B03 책임)
- 원시 1초 배치마다 추천하지 않는다. B05가 1분·일 집계와 개인 기준선·`care_scores`를 갱신하고, 다음 중 **새 사건/변화**가 확정될 때만 B03 `ensure_case` → 자동 추천 후보 이벤트를 만든다.
  1. `care_scores.trend`가 `sudden_drop` 또는 `gradual_decline`으로 새로 확정(같은 `change_date`/동일 사건은 반복 금지).
  2. `daily_metrics.gait_changed=true`가 개인 프로필 대비 새로 확인되거나 `safety`(최근 7유효일 정지 시간 중앙값 ≥180분이면서 평소 대비 50% 초과) 조건이 성립.
  3. B05 자세 이상(`posture`) 또는 엣지 `edge_alert(no_motion)`가 `event_key`로 새로 생성됨.
  4. 복지사가 케이스에서 직접 `POST /agent/ask` 요청.
- `collection_status`가 `ok`/`virtual`이 아니거나 유효일이 5일 미만이면 `agent_ask`는 `blocked=no_signal|few_days`로 후보·LLM 설명을 만들지 않는다. 센서 오류·통신 중단(raw null·stale)은 활동량 감소 사건으로 바꾸지 않는다.
- `sos`, `needs_help`, `no_contact`, 안부 마감 `no_answer`에 따른 보호자/복지사 인계는 B03가 추천 생성·LLM·RAG 성공 여부와 무관하게 먼저 수행한다. 긴급 흐름이 LLM을 기다리지 않는다.

### 2-2. 호출 계약과 순서
1. B05/B03 트랜잭션에서 `cases`, `case_events`, `checkins`/알림 대기행을 확정·커밋한다. 이 트랜잭션 안에서 LLM을 호출하지 않는다.
2. 커밋 뒤 B03/B07 작업(job) 또는 이벤트 핸들러가 `agent.service.agent_ask(conn, worker_user, case_id)`를 호출한다. HTTP 인증이 없는 내부 호출은 담당 복지사 user dict를 DB에서 읽어 전달한다.
3. `agent_ask`는 같은 `case_id`의 마지막 `agent_runs`가 **질문 없음 + `llm="ok"` + 같은 `input_hash`**이면 저장 결과를 재사용한다. 동일 센서·facts·corpus로 반복 호출해도 LLM·저장 실행이 늘지 않는다. `timeout/invalid/skipped`는 재시도 가능하다.
4. 사건 중복은 `case_events (elder_id,event_key)` UNIQUE와 `cases` 열린 케이스 부분 UNIQUE로 막고, 알림 반복은 `notifications (user_id,dedup_key)`와 `notification_outbox.notification_id` UNIQUE·B07 outbox로 막는다.
5. LLM은 18초 절대 마감이며 실패 시 `answer:null`, `llm:timeout|invalid|skipped`, `note:"설명 없이 규칙으로 고른 결과입니다"`로 규칙 후보·그룹·근거 메타를 유지한다. 실패해도 케이스·안부·인계·알림은 유지된다.
6. 추천 결과는 `agent_runs`+`rag_retrievals`에 같은 트랜잭션으로 저장하고, `GET /cases/{id}`의 `last_run`/화면 투영은 B03/B04가 이 저장 결과를 읽는다.

### 2-3. 세션 간 입력·출력 요약
- **B05 → B06**: `care_scores(trend, change_date, source)`, `baselines(metric='steps', median)`, `daily_metrics(valid=true 최근 42일: date, steps, gait_changed, still_max_min, stance_diff_pct, stride_cv_pct, heel_to_ball_ms)`, `elders.region_code/dong/lat/lng/virtual_history`, `collection_status`, 선택 `source`. 원시 배치·IMU 원문은 전달하지 않는다.
- **B03 → B06**: `case_id`, `facts`, `need_type`, `virtual_history`, 최신 보호자 메모(전화/주민번호 마스킹), 사건 `event_key`/트리거. `case status='closed'`면 `CONFLICT`.
- **B06 → B03/B04/프론트**: `agent_runs`/`rag_retrievals` 저장 결과와 `/api/v1/agent/ask` 응답(`classification`, `recommendations`, `unconfirmed`, `tool_calls`, `llm`, `note`, `empty_sources`). 후보 밖 서비스·자격 확정·낙상/진단 표현은 금지된다.

## 3. 품질 검증 결과 요약(참고)
- 기존 `tests/fixtures/rag/evaluation/` 결과는 보존했다.
- 추가 검증은 `tests/fixtures/rag/quality_validation_v2/`에 분리 저장했다: 신규 49개 상황, 신규 6개 질의, 개인화 5개 비교, 모의 LLM 필터 6개.
- 실제 로컬 PostgreSQL 샘플 데이터 검증과 가짜 LLM 기반 모의 검증을 보고서·그래프에서 색과 라벨로 구분했다.
