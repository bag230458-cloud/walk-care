# B06 RAG·공공데이터 연동 계약 및 기존 자료 확인 노트

이 문서는 `telescopefish-backend-v3`의 RAG 추천 데이터베이스·검색·추천 기능과 다른 개발 세션(B03/B05/프론트)을 연결하기 위한 입력·출력 계약이다. 상위 Farming 프로젝트의 `app/`, `ml/`, `web/`, 발표 DB는 읽기만 했고 수정하지 않았다.

## 1. 기존 Farming 프로젝트에서 확인한 내용 (읽기 전용)

### 1-1. AI 학습 결과
- `ml/evaluation/final_metrics.json`, `final_selection.json`: SIMUL IMU 데이터(32명)에서 선택 모델은 `logistic_regression_selected` (`simul-imu-lr-v1.0.0`), 36개 특징, 배포 파일 `ml/models/imu_walking_standing_v1.json`.
- 검증 성능: accuracy 0.99973, balanced accuracy 0.99983, macro F1 0.99959. 테스트 성능: accuracy 0.99894, balanced accuracy 0.99762, macro F1 0.99847.
- 딥러닝 비교: `cnn1d` test accuracy 0.99979/macro F1 0.99969, `cnn_lstm` validation 지표가 선형 모델과 동률이었으나 배포 크기·CPU 지연에서 선형 모델 선택.
- `docs/service-matching.md` 결정: 이 공개 자료 기반 걸음새 모델(AUC 0.77, PhysioNet gaitpdb)은 **판정과 추천에 쓰지 않는다.** v3 개인 분석은 사람별 중앙값·MAD·CUSUM(걸음 수)과 개인 학습 `gait_changed`(걸음새)를 사용한다. 본 B06 추천은 `gait_score`를 쓰지 않고 `daily_metrics.gait_changed`와 `care_scores.trend`만 입력으로 받는다.

### 1-2. 센서 수신 구조 (기존 프로젝트와 v3 분리)
- 기존 Farming: ESP32가 50Hz로 읽어 1초 묶음 전송. `app/sensor_incremental.py`/`slipper.py`가 발별 contact/still/gait 특징을 증분 계산하고, 기존 11열 패킷 계약을 사용했다(FSR4 + IMU 6축 + 시각). 기존 SQLite/서버와 발표 DB는 v3 작업에서 제외한다.
- v3 목표 계약(`docs/api-db-spec.md`): `POST /api/v1/ingest/batch`, `X-Device-Key`, 50Hz, 1초 묶음, 9열 `[t, ax, ay, az, gx, gy, gz, fsr_heel, fsr_ball]`, IMU는 ±8g/±500°/s 원시 정수 또는 읽기 실패 시 6축 모두 `null`, FSR 0~4095. **기존 11열/`left,right`/`X-Device-Token`과 섞지 않는다.**
- B06는 원시 센서를 직접 받지 않는다. B05가 만든 결과만 소비한다.

### 1-3. 개인별 활동 분석 방식
- 기존 `app/activity.py`: 개인 유효일 기준선 최소 5일·최대 28일, 급락은 MAD 기반 z ≤ -3.5 연속 이틀, 점진 하락은 CUSUM(4σ), 하루 하락은 확정하지 않음, 결측/미수신은 0걸음이 아닌 `missing`으로 구분.
- 기존 `app/baseline.py`: 활동 시간·정지 시간·걸음 간격 변동·좌우 접지 비대칭·뒤꿈치→발볼 시간 등의 개인 기준선을 분리하고, 실측 Arduino 임계값은 실제 검증 전 미확정으로 둔다.
- v3 `docs/gait-signals.md`, `docs/backend/data-quality.md`, B05 작업서가 최종 계약이다. B06는 `valid=true` 일별 기록과 최신 판정을 읽기만 한다.

### 1-4. 백엔드 설계
- v3는 Supabase PostgreSQL `care_app`, psycopg3, SQL 마이그레이션, 업무 테이블 32개(`rag_documents`, `rag_chunks`, `rag_retrievals` 포함), `welfare_services`, `places`, `weather_alerts`, `cache_status`, `agent_runs`를 사용한다.
- 표준 검색은 벡터 DB·임베딩 API 없이 BM25(k1=1.5, b=0.75)이며, 검색 근거 원문과 ID·버전을 저장한다.

### 1-5. 공공데이터 API 목록
- 중앙부처복지서비스(15090532, 일 100건 한도), 지자체복지서비스(15108347, 일 1,000건), 사회서비스 제공기관 정보, 사회서비스 공통코드, 사회복지시설정보, 전국무료급식소 표준데이터, 기상특보 `getPwnCd` 7종. 인증키는 `DATA_GO_KR_KEY` 환경변수만 사용한다.
- 본 세션에서는 실제 외부 API를 호출하지 않고 `data/samples/**`와 `data/place-samples.json` 샘플로만 수집·폴백·검색을 검증했다.

## 2. B06 구현 입력·출력 계약

### 2-1. 공공데이터 캐시 (`server/app/welfare/service.py`)
- `load_samples(conn)` → 원천별 `cache_status`가 없을 때만 샘플을 적재. `central` 130, `local` 4(상세 1 포함), `facility` 30, `meal` 14(중구 운영종료 1 + 인근 공개 샘플 13), `provider` 0, `weather` 0건. 같은 원문 재적재 시 행 증가 없음. 적재 후 RAG 동기화 실행.
- 조회 함수(고정 시그니처): `search_services(conn, region_code=None, target=None, keywords=None, limit=10)`, `get_service(conn, service_id)`, `search_places(conn, lat=None, lng=None, radius_m=1500, types=None)`, `active_alerts(conn, region_code)`.
- `refresh_cache(conn, source, client=None)` → `{source, cache, count, fetched_at, error}`. 키 없음 `no_key`, 제공기관 `use_command`, 실패 시 기존 `cache/count/fetched_at` 보존. 실제 API 호출은 `DATA_GO_KR_KEY`가 있을 때만 하며 테스트에서는 호출하지 않음.
- API: `GET /api/v1/welfare/services`, `GET /api/v1/welfare/services/{service_id}`, `GET /api/v1/places/nearby`, `GET /api/v1/weather/alerts`, `POST /api/v1/admin/cache/refresh`.

### 2-2. RAG (`server/app/rag/**`)
- 청크: 최대 800자, overlap 100자, `chunker_version="c-800-100-v1"`.
- 토큰: 공백 토큰 + 한글 2/3-gram(중복 포함 배열), `tokenizer_version="tok-ko23-v1"`.
- 문서: 서비스 `summary/target/criteria/benefit/apply`, 시설/급식 `facility`. 원문은 자르지 않고 필드별로 분리해 저장(앞뒤 공백만 제거). `content_hash` = SHA-256, `document_version` = hash 앞 16자 + chunker/tokenizer 버전.
- 재색인: 같은 대상·section·content_hash는 기존 문서를 재활성화하고 청크를 늘리지 않음. 내용 변경 시 기존 active 비활성화 후 새 버전·청크 삽입. 과거 내용으로 되돌리면 기존 문서 재활성화.
- 검색: `rag.service.retrieve(conn, query, service_ids=[...], place_ids=[...], top_k=8)` → 후보·지역에 한정된 BM25 hit `{chunk_id, document_id, ordinal, score, source, service_id, place_id, section, title, content, content_hash, document_version, tokenizer_version, chunker_version, cache, fetched_at}`. 점수 0 제외, 동점은 `document_id, ordinal`.
- 장기 보존: `store_retrieval(conn, agent_run_id, query, hits, corpus_hash)` → `rag_retrievals.hits`에 원문·ID·버전·점수·조회시각 스냅샷.
- 다른 세션이 호출할 지점: B05/분석이 문서를 갱신하면 `rag.service.sync_all(conn)` 또는 `sync_document(...)`를 같은 트랜잭션에서 호출한다.

### 2-3. B05/분석 → B06 입력으로 필요한 항목
- `care_scores`: `elder_id`, `source`, 최신 `computed_at,id` 순의 `trend`, `change_date` (B06가 재판정하지 않음).
- `baselines`: `source`, `metric='steps'`, 최신 `as_of`의 `median`.
- `daily_metrics`: 최근 42일, `valid=true`, 최신 기록과 같은 `source`의 `date, steps, gait_changed, still_max_min, stance_diff_pct, stride_cv_pct, heel_to_ball_ms`.
- `elders`: `alias, birth_year, dong, region_code, lat, lng(동 중심), virtual_history`; `collection_status`는 `ok/virtual`만 정상 분류, 그 외 `blocked=no_signal`.
- `cases`: `elder_id, status, facts{ltc_grade,lives_alone,low_income}, need_type`.
- 보호자 메모가 LLM에 전달될 경우 전화번호·주민번호 모양은 `[가림]`으로 마스킹한다. 원시 센서·정확한 좌표·이름·연락처는 LLM에 전달하지 않는다.

### 2-4. B06 → 프론트/B03/B04 출력
- `agent.service.agent_ask(conn, user, case_id, question=None)` 및 `POST /api/v1/agent/ask` (`worker`).
  - 응답: `{run_id, answer, llm, note, classification, facts, recommendations, unconfirmed, tool_calls, empty_sources}`.
  - `classification`: `{type, measured, label, direction, safety, agrees, rules_version, blocked, signals, questions}`. 방향은 `gait_changed`로만 결정하고 `signals`는 설명용.
  - 추천: 서비스 `{kind, source, service_id, name, reason, summary, basis, group, group_reason, eligibility, apply, contact, link, usage, cited_from}`; 시설/급식 `{kind, source, place_id, name, facility_group, subtype, distance_m, extra, group, group_reason, cited_from}`.
  - `eligibility.status`는 항상 `needs_check`, `group`은 `first/check/excluded`. RAG 순위로 후보·그룹·시설 순서를 바꾸지 않는다.
- `reclassify(conn, case_id, facts, need_type)`: LLM 없이 `cases.facts/need_type`과 마지막 `agent_runs` 추천을 갱신. 방향이 바뀌면 기존 `answer` 제거·`llm="skipped"`.
- 저장: `agent_runs`에는 질문·답변·추천·미확인·도구호출·분류·사실·llm 상태·`input_hash`를, `rag_retrievals`에는 검색 query·retriever_version·corpus_hash·hits 스냅샷을 같은 트랜잭션에 저장한다.

### 2-5. 트리거·중복·긴급·안전 경계 (다른 세션과 합의할 계약)
- **생성 시점:** 원시 배치마다 추천하지 않는다. B03/B05가 `case_events`/케이스 상태/점수·일별 `gait_changed`의 의미 있는 변화나 새 위험 사건을 확정했을 때만 `POST /agent/ask`를 호출한다.
- **중복 방지:** 질문 없는 동일 입력(facts/need_type/분류·후보 fetched_at/corpus_hash 포함 `input_hash`)이 마지막 실행과 같고 `llm="ok"`이면 저장 결과를 재사용하고 LLM을 다시 부르지 않는다. `timeout/invalid/skipped`는 재시도한다. 질문은 기존 후보·그룹을 바꾸지 않고 설명만 바꾼다. 반복 알림은 B03/B07의 `notifications.dedup_key`·`notification_outbox`와 함께 별도로 억제한다.
- **긴급 흐름 독립성:** `sos`, 자세 이상, 안부 마감/이관, 보호자·복지사 인계는 `agent_ask`/LLM/RAG 성공 여부와 무관하게 B03가 먼저 처리한다. LLM 키 없음/타임아웃/검증 실패는 `llm` 상태와 `answer:null`, `note`만 남기고 규칙 후보는 유지한다.
- **오류·미수신 구분:** `collection_status`가 `stale/none/withdrawn`이거나 유효일이 5일 미만이면 `blocked=no_signal|few_days`로 분류·후보를 만들지 않는다. `sensor_error`/raw null/통신 끊김을 활동량 급감으로 바꾸지 않는다. 원시 센서 값은 RAG/LLM 입력에 넣지 않는다.
- **비진단:** `낙상 의심` fixture는 진단이 아니라 `unstable + safety` 확인 신호다. LLM 필터가 `낙상/진단/위험군/자격 확정` 문장을 제거한다.
- **근거:** 검색된 청크가 없으면 LLM을 부르지 않는다. 후보 밖 ID·다른 서비스 청크 인용·원문 내 지시문은 데이터로만 다루고 거부/필터한다.

## 3. 독립 검증 fixture와 평가 결과
- `server/tests/fixtures/rag/expected_queries.json`: 식사·외출·방문요양·사회적 고립 고정 질의와 기대 청크.
- `server/tests/fixtures/rag/scenarios.json`: 정상 보행, 활동량 급감, 점진적 감소, 보행 불안정, 낙상 의심(확인 신호), 장시간 정지, 센서 연결 중단, facts/가상이력 추천 케이스.
- `server/tests/fixtures/rag/evaluation/`: 실제 로컬 PostgreSQL fixture 실행 결과(`metrics.json`, `evaluation_report.md`, `evaluation_summary.svg`).
- 미연결 범위: 실제 센서 수신(B05), 실제 사례 자동 생성/알림(B03/B07), 운영 Supabase, 실제 공공 API·LLM·Push 호출은 이번 독립 검증 범위에 포함하지 않았다.
