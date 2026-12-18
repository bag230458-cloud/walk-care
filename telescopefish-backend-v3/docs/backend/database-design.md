# 백엔드 DB 설계 v3

상태: 합의한 방향을 반영한 설계 v3, DB·마이그레이션 미구현. **Supabase PostgreSQL + FastAPI + 기존 프론트 API 호환 + BM25 RAG**를 적용한다. 테이블·컬럼 계약은 `docs/api-db-spec.md`의 DB 절에도 반영했다. B01은 두 문서의 일치 여부를 확인하고 DB부터 구현한다. API 경로와 화면 응답 필드 이름은 바꾸지 않는다.

## 1. 목표와 기준

- 복지사 웹, 보호자·어르신 PWA가 서로 다른 기기에서도 같은 상태를 읽는다.
- 보행 변화 → 보호자 요청 → 복지사 확인 → RAG 추천 → 상담 → 연계 → 종결을 저장한다.
- 서버 재시작 뒤에도 마감, 동의, 연계, RAG 근거가 남는다.
- 근거: `docs/api-db-spec.md`, `docs/web-mock-data.md`, `docs/features/`, 프론트 프롬프트 P14·P10·P11·P15와 최신 보완 P21~P24. 현재 `web/src/api/mock.ts`는 예전 시험 구현이므로 DB 설계의 기준으로 복사하지 않는다.
- 기존 명세는 24개라고 쓰였으나 목록은 `elder_reports`를 포함한 **25개**다. 이 설계는 기존 25개를 유지하고 7개를 더한 **32개 업무 테이블**이다. 마이그레이션 관리용 `schema_migrations`는 별도다.

## 2. 기술과 범위

| 항목 | 결정 |
| --- | --- |
| DB | **Supabase PostgreSQL**. 로컬 검증 기준 PostgreSQL 17, 연결 정보는 서버 환경변수 |
| 접근 | FastAPI 서버만 DB 접근, psycopg 3, SQL 마이그레이션. ORM·Supabase Auth·Realtime 전제 없음 |
| 스키마 | **앱 전용 `care_app`**. Supabase의 auth/storage 등 관리 스키마와 분리. 테스트는 실행마다 별도 스키마와 연결 사용 |
| 시각 | DB는 `timestamptz`, 일별 날짜는 KST로 계산한 `date`. API에서 `+09:00`으로 변환 |
| 식별자 | 기존 `serial`·`bigserial` 계열 유지. 사용자·대상자·케이스는 integer, 고빈도 기록은 bigint |
| 정형 데이터 | 관계·상태·검색 기준은 컬럼/FK/제약으로 저장 |
| JSONB | 센서 배열, 점수 근거, 버전 있는 학습 특징, 외부 응답 원문, 추천 결과·근거 스냅샷 |
| RAG | **원문 → 청크 → 검색 → 근거를 붙인 생성**. 기본 검색은 한국어 문자 n-gram BM25. 별도 벡터 DB·임베딩 API·pgvector는 이번 필수 범위에 넣지 않음 |

RAG는 벡터 검색과 같은 뜻이 아니다. 첫 구현은 외부 임베딩 비용과 DB 확장 의존성 없이 검색·근거 생성을 완성한다. BM25는 아래 `rag_chunks`의 원문·토큰을 대상으로 서버에서 계산한다. 이 설계에서 임베딩을 만들었다거나 의미 검색을 구현했다고 보고하면 안 된다. 벡터 검색을 추가할 때는 모델·차원·버전·평가 자료와 별도 마이그레이션을 정한다.

### Supabase 연결과 접근 경계

- 앱 DB는 care_app 스키마에만 생성한다. auth·storage·extensions 등 기존 관리 객체는 수정하지 않는다. 테스트용 스키마 이름은 별도 생성한다.
- 브라우저에 DB 비밀번호·연결 문자열·service role 키를 넣지 않는다. 브라우저 인증은 기존 FastAPI 토큰이다. Supabase Auth나 Realtime을 필수로 추가하지 않는다.
- care_app은 브라우저용 Data API의 노출 스키마로 등록하지 않는다. PUBLIC 및 사용 가능한 anon/authenticated 역할에는 앱 스키마·테이블·시퀀스 접근을 허용하지 않는다. 서버 DB 연결 역할만 필요한 권한을 가진다. Supabase 관리 권한을 브라우저 역할로 오인하지 않는다.
- 마이그레이션 연결과 실행 연결은 환경변수로 구분할 수 있다. 실제 연결 주소·SSL·풀링 방식은 프로젝트가 제공한 연결 설정을 사용하며, 포트나 비밀번호를 추측하지 않는다. 마이그레이션 잠금은 같은 DB 세션에서 획득·해제한다.
- 구현 완료는 로컬 PostgreSQL에서 먼저 검증한다. Supabase 자격증명이 없으면 실제 연결 검증은 미수행으로 표시한다. 프로젝트 생성·배포 DB 초기화는 이 문서 작업에 포함되지 않는다.

## 3. 관계도

```mermaid
erDiagram
    users ||--o{ elders : worker_id
    users ||--o{ guardians : user_id
    elders ||--o{ guardians : elder_id
    elders ||--o{ consents : elder_id
    elders ||--o{ devices : elder_id
    devices ||--o{ gait_batches : device_id
    elders ||--o{ gait_profiles : elder_id
    elders ||--o{ step_cycles : elder_id
    elders ||--o{ minute_stats : elder_id
    elders ||--o{ daily_metrics : elder_id
    elders ||--o{ baselines : elder_id
    elders ||--o{ care_scores : elder_id
    elders ||--o{ cases : elder_id
    cases ||--o{ case_events : case_id
    cases ||--o{ checkins : case_id
    cases ||--o{ consults : case_id
    cases ||--o{ service_links : case_id
    elders ||--o{ elder_reports : elder_id
    users ||--o{ notifications : user_id
    notifications ||--o| notification_outbox : notification_id
    users ||--o{ push_subscriptions : user_id
    elders ||--o{ demo_runs : elder_id
    welfare_services ||--o{ rag_documents : service_ref
    places ||--o{ rag_documents : place_id
    rag_documents ||--o{ rag_chunks : document_id
    cases ||--o{ agent_runs : case_id
    agent_runs ||--o{ rag_retrievals : agent_run_id
```

`access_logs`, `weather_alerts`, `cache_status`도 아래 목록에 포함된다. 추천은 공공서비스/시설과 사건을 연결하지만 개인정보는 검색 코퍼스에 넣지 않는다.

## 4. 전체 테이블

아래의 `?`는 nullable, 생략은 NOT NULL이다. 기본값이 없는 필수 컬럼은 INSERT에서 지정한다. 기존 명세의 이름은 유지한다. 컬럼의 숫자 타입은 원래 명세를 기본으로 하고 아래에 명시한 변경을 적용한다.

### 타입과 기본값 표기

| 컬럼 종류 | SQL 타입·기본값 |
| --- | --- |
| 일반 id·외래키 | 기존 id는 serial, 대응 FK는 integer. 명시된 bigint id는 bigserial, 대응 FK는 bigint |
| 기기·공공서비스 ID | device_id, service_id, source_id는 text. 원천이 숫자처럼 보여도 정수로 바꾸지 않음 |
| 시각·날짜 | *_at, minute은 timestamptz. date/as_of/next_date/virtual_date는 date. t0_ms는 bigint |
| 상태·코드·이름·문장·해시 | text. source/role/kind/status 등의 값 목록은 CHECK로 제한 |
| 수량·순서·분·초·측정 밀리초 | integer. steps, *_min, *_ms, hz, day, total_days, ordinal, token_count, offsets, attempts 등. t0_ms/boot는 bigint 예외 |
| 비율·점수 구성값·좌표·배속 | numeric. *_pct, load_ratio_lr, *_pts, median, mad, cusum, lat, lng, speed, seconds_per_day. 총 score는 integer |
| 플래그 | boolean. valid, granted, worn, is_demo, active, gait_changed 등 |
| 구조화 필드 | jsonb. 배열은 [], 객체는 {} 기본값. nullable이라고 명시한 JSON은 SQL NULL과 빈 객체를 구분 |
| 생성 시각 | created_at/received_at/accepted_at 기본 now(). opened_at/sent_at/deadline_at/held_at/occurred_at은 서비스가 사건 시각 지정 |
| 문서 버전·hash·dedup_key | text. hash는 서버에서 계산한 SHA-256 hex. dedup_key는 업무 사건별로 안정적으로 구성 |

모든 scalar 수량은 측정하지 못하면 nullable 컬럼에 SQL NULL을 넣는다. 자동으로 0을 기본값으로 삼지 않는다. demo_runs.day·outbox.attempts처럼 실제 초기값이 0인 진행 카운터만 0이다. rag_chunks.start_offset/end_offset은 integer다. 초 단위 진행 간격은 소수 허용 여부를 서비스 입력 검증에서 고정한다.

### 4-1. 사람·권한·동의: 5개

| 테이블 | 컬럼 | 키·제약·인덱스 |
| --- | --- | --- |
| `users` | id, role, username, password_hash, display_name, created_at, updated_at | PK id; UNIQUE username; role=worker/guardian/elder/admin |
| `elders` | id, alias, birth_year?, sex?, region_code, dong, lat?, lng?, worker_id, user_id?, virtual_history jsonb default [], is_demo bool default false, created_at, updated_at | FK worker_id/user_id→users; UNIQUE user_id(어르신 계정 1명당 대상자 1명); INDEX(worker_id, region_code); 좌표는 동 중심만, 위도·경도는 둘 다 있거나 둘 다 없음 |
| `guardians` | elder_id, user_id, relation, priority int default 1, updated_at | PK(elder_id,user_id); FK 양쪽; priority>0; INDEX(user_id,elder_id). 주 보호자는 priority, user_id 순으로 선택 |
| `consents` | id, elder_id, scope, granted bool, changed_by, changed_at | FK elder_id/changed_by; scope=gait/guardian_alert; INDEX(elder_id,scope,changed_at DESC,id DESC). 최신 행 기준, 같은 시각이면 id로 결정 |
| `access_logs` | id bigint, user_id, action, target_type, target_id, at, ip? | FK user_id; INDEX(target_type,target_id,at); 원문 메모·인증 토큰은 저장하지 않음 |

worker_id가 실제 worker 역할인지, guardians.user_id가 guardian인지 등 다른 행을 확인해야 하는 조건은 서비스 트랜잭션에서 검증한다. SQL CHECK 안에 다른 테이블을 조회하는 식을 넣지 않는다. 실명·전화번호·정확한 거주지는 저장하지 않는다.

### 4-2. 기기·보행: 7개

| 테이블 | 컬럼 | 키·제약·인덱스 |
| --- | --- | --- |
| `devices` | device_id text, elder_id, side, fw?, key_hash, last_seen_at?, last_boot bigint?, last_seq int?, last_rssi int?, updated_at | PK device_id; FK elder_id; UNIQUE(elder_id,side); side=L/R |
| `gait_batches` | id bigint, device_id, boot bigint, seq int, t0_ms bigint, clock, hz int, samples jsonb, events jsonb, alert jsonb?, received_at, processed_at? | PK id; FK device_id; UNIQUE(device_id,boot,seq); hz=50; clock=ntp/uptime; seq>=1; INDEX(device_id,t0_ms), INDEX(received_at) |
| **`ingest_receipts`** | device_id, boot bigint, seq int, accepted_at | PK(device_id,boot,seq); FK device_id; 원시 묶음 TTL 뒤에도 중복 방지 유지 |
| `gait_profiles` | elder_id, version, window_s int, sides, stand jsonb, features jsonb, n_windows int, recorded_at, created_at | **PK(elder_id,version,window_s)**; FK elder_id; window_s>0, n_windows>0; INDEX(elder_id,window_s,created_at DESC). 같은 버전의 10초·30초 학습을 함께 저장 |
| `step_cycles` | id bigint, elder_id, side, source, heel_at, ball_at?, toe_off_at?, stance_ms?, stride_ms?, heel_to_ball_ms?, peak_heel?, peak_ball? | PK id; FK elder_id; UNIQUE(elder_id,side,source,heel_at); INDEX(elder_id,source,heel_at). 미완성 주기의 값은 null 허용 |
| `minute_stats` | elder_id, minute, side, source, steps?, still_s?, worn? bool, updated_at | PK(elder_id,minute,side,source); FK elder_id; steps>=0; still_s 0..60; INDEX(elder_id,source,minute) |
| `daily_metrics` | elder_id, date, source, valid bool, steps?, active_min?, still_max_min?, night_still_min?, stance_diff_pct?, stride_diff_pct?, stride_cv_pct?, heel_to_ball_ms?, load_ratio_lr?, gait_changed? bool, gait_out? int, gait_valid? int, wear_min?, missing_reason? jsonb, updated_at | PK(elder_id,date,source); FK elder_id; 수량·시간은 음수 금지, gait_out<=gait_valid; INDEX(elder_id,source,date DESC) |

`gait_batches`는 실제 기기 입력만 저장한다. 공개 재생은 실측 기기를 위조하지 않고 공통 `process_batch()`에서 `step_cycles`·`minute_stats`를 만든다. 실시간 버퍼는 출처·대상자·발별로 나누며 재시작 시 비워도 된다.

source는 slipper/replay/virtual이다. 실제 허용 입력은 step_cycles·minute_stats에서 slipper/replay, daily_metrics·baselines·care_scores에서 세 종류다. virtual은 is_demo 대상자에만 허용하는 서비스 검증을 둔다. gait_profiles는 실측 개인 학습용이며 replay와 섞어 쓰지 않는다.

### 4-3. 분석·업무·알림: 기존 9개 + 신규 3개 = 12개

| 테이블 | 컬럼 | 키·제약·인덱스 |
| --- | --- | --- |
| `baselines` | elder_id, **source**, metric, as_of date, median?, mad?, n_valid_days int, status, cusum?, updated_at | **PK(elder_id,source,metric,as_of)**; FK elder_id; status=forming/ready; mad>=0; n_valid_days>=0 |
| `care_scores` | id, elder_id, **source**, computed_at, score? int, level?, trend, change_date? date, activity_pts?, stability_pts?, gap_pts?, env_pts?, evidence jsonb default [], missing jsonb default [], weights_version | FK elder_id; score 0..100; level=low/watch/high 또는 null; trend=forming/stable/sudden_drop/gradual_decline; INDEX(elder_id,source,computed_at DESC,id DESC) |
| `cases` | id, elder_id, trigger, score_id?, status, assignee_id, opened_at, closed_at?, outcome?, reasons jsonb default [], escalated_at?, escalate_reason?, **facts jsonb default 세 항목 모두 unknown, need_type?**, updated_at | FK elder_id/score_id/assignee_id; **부분 UNIQUE(elder_id) WHERE status<>'closed'**; INDEX(assignee_id,status,opened_at); UNIQUE(id,elder_id)는 복합 FK용 |
| `checkins` | id, case_id, **elder_id**, target_user_id, sent_at, deadline_at, answered_at?, result?, note?, requested_by, late_result?, late_note?, late_at?, updated_at | FK(case_id,elder_id)→cases(id,elder_id); FK target_user_id; **부분 UNIQUE(case_id) WHERE result IS NULL**; INDEX(deadline_at) WHERE result IS NULL; INDEX(target_user_id,sent_at DESC) |
| `consults` | id, case_id, worker_id, held_at, summary, decision, next_action?, next_date? | FK case_id/worker_id; summary는 앞뒤 공백 제거 후 빈 문자열 금지; decision=link/monitor/false_alarm/no_need; INDEX(case_id,held_at DESC,id DESC) |
| `service_links` | id, case_id, consult_id, source, service_id?, place_id?, name, status, requested_at?, updated_at | FK case_id/consult_id; FK(source,service_id)→welfare_services(source,service_id); FK place_id→places; 서비스/시설 중 정확히 하나만 참조; UNIQUE(case_id,source,service_id) WHERE service_id IS NOT NULL; UNIQUE(case_id,place_id) WHERE place_id IS NOT NULL |
| `elder_reports` | id, elder_id, kind, case_id?, created_at | FK elder_id/case_id; kind=ok/sick/no_meal/no_sleep/lonely/hospital/sos; INDEX(elder_id,created_at DESC,id DESC); INDEX(elder_id,created_at DESC) WHERE kind='sos' |
| `notifications` | id, user_id, kind, title, body, case_id?, created_at, read_at?, **dedup_key text**, updated_at | FK user_id/case_id; UNIQUE(user_id,dedup_key); INDEX(user_id,created_at DESC,id DESC); INDEX(user_id,read_at) |
| `push_subscriptions` | id, user_id, endpoint, p256dh, auth, created_at, updated_at | FK user_id; UNIQUE endpoint; INDEX(user_id) |
| **`case_events`** | id bigint, case_id, elder_id, source?, event_key text, trigger, text, occurred_at, created_at | FK(case_id,elder_id)→cases(id,elder_id); **UNIQUE(elder_id,event_key)**. event_key에 source 포함; INDEX(case_id,occurred_at,id) |
| **`demo_runs`** | id, elder_id, kind, dataset?, subject?, speed?, seconds_per_day?, started_at, next_tick_at?, virtual_date? date, day int default 0, total_days int, status, stopped_at?, updated_at | FK elder_id; kind=timeline/replay; status=running/completed/stopped/failed; 부분 UNIQUE(elder_id,kind) WHERE status='running'; INDEX(status,next_tick_at) |
| **`notification_outbox`** | id bigint, notification_id, status, attempts int default 0, available_at, locked_at?, completed_at?, last_error?, delivery_state jsonb default {}, updated_at | FK notification_id; UNIQUE notification_id; status=pending/processing/sent/failed/skipped; INDEX(available_at,id) WHERE status='pending' |

- `cases.facts`: ltc_grade/lives_alone/low_income 세 값, 각각 yes/no/unknown. 초기값은 모두 unknown이다.
- CHECK·부분 UNIQUE의 구체 SQL은 B01이 위 계약에 맞춰 구현한다.
- service_links.source는 서비스 참조면 central/local, 시설 참조면 provider/facility/meal이며 실제 places.kind와 같아야 한다. 서비스 키와 시설 키의 배타성은 CHECK, 시설 종류 일치는 서비스 검증으로 보장한다.
- cases.score_id가 있으면 같은 elder_id의 점수인지 검증한다. elder_reports.case_id도 같은 elder_id의 케이스여야 한다. 별도 복합 FK를 추가할 경우 참조 대상에 UNIQUE(id,elder_id)를 먼저 만든다.

`cases.trigger`는 sudden_drop/gradual_decline/threshold/posture/edge_alert/manual/sos, status는 candidate/checking/escalated/consulting/closed다. `need_type`은 mobility/outing/unstable/steady 또는 null이다. outcome은 linked/stable/declined 또는 null이다. `escalate_reason`은 기존 API 명세 목록을 그대로 사용한다.

`checkins.result`는 ok/needs_help/no_contact/no_answer/cancelled 또는 null, `late_result`는 ok/needs_help/no_contact 또는 null이다. deadline_at>sent_at, note·late_note는 최대 200자다. result가 null이면 answered_at도 null이다. late_result/late_note/late_at의 정합성은 late_note가 생략 가능하다는 점을 고려한다. 마감·현재 시각 의존 조건은 CHECK CURRENT_TIMESTAMP로 고정하지 않고 서비스에서 판정한다.

`notifications.kind`는 API의 기존 다섯 종류를 유지한다. SOS는 case_escalated, 신청 요청은 checkin_answer와 같은 종류를 억지로 재사용하지 않는다. 신청 요청은 service_links.requested_at 폴링으로 먼저 제공한다. 별도 알림 종류가 필요하면 API 계약 변경 작업으로 남긴다.

### 4-4. 공공데이터·추천: 기존 5개 + RAG 3개 = 8개

| 테이블 | 컬럼 | 키·제약·인덱스 |
| --- | --- | --- |
| `welfare_services` | source, service_id, region_code?, name, summary?, target?, detail jsonb default {}, cache, fetched_at, updated_at | PK(source,service_id); source=central/local; INDEX(region_code,source); cache=live/sample |
| `places` | id, kind, name, address?, lat?, lng?, phone?, source_id, extra jsonb default {}, cache, fetched_at, updated_at | PK id; UNIQUE(kind,source_id); kind=provider/facility/meal; INDEX(kind,lat,lng); 좌표는 둘 다 있거나 둘 다 없음 |
| `weather_alerts` | id, region_code, kind, level, starts_at, ends_at?, fetched_at, cache, updated_at | PK id; kind=cold/heat; INDEX(region_code,starts_at); 종료 시각은 시작보다 뒤 |
| `cache_status` | source, cache, count int, fetched_at, error?, updated_at | PK source; source=central/local/provider/facility/meal/weather; count>=0; 0건도 조회 이력 저장 |
| `agent_runs` | id, case_id, requested_by, question?, answer?, recommendations jsonb default [], unconfirmed jsonb default [], tool_calls jsonb default [], model?, classification jsonb, facts jsonb, llm, input_hash, created_at, updated_at | FK case_id/requested_by; llm=ok/skipped/timeout/invalid; INDEX(case_id,created_at DESC,id DESC); INDEX(case_id,input_hash) |
| **`rag_documents`** | id bigint, source, service_id?, place_id?, section, title, content text, content_hash text, document_version text, source_url?, cache, fetched_at, created_at, active bool default true, updated_at | FK(source,service_id)→welfare_services; FK place_id→places; 서비스/시설 중 하나만 참조; UNIQUE(source,service_id,section,content_hash) WHERE service_id IS NOT NULL; UNIQUE(place_id,section,content_hash) WHERE place_id IS NOT NULL |
| **`rag_chunks`** | id bigint, document_id bigint, ordinal int, content text, start_offset int, end_offset int, tokens jsonb, token_count int, tokenizer_version text, chunker_version text, created_at | FK document_id; UNIQUE(document_id,ordinal); INDEX(document_id); ordinal>=0; start_offset>=0; end_offset>start_offset; token_count>0; content는 비어 있지 않음 |
| **`rag_retrievals`** | id bigint, agent_run_id, query text, retriever_version text, corpus_hash text, hits jsonb, retrieved_at | FK agent_run_id; INDEX(agent_run_id,retrieved_at); hits에는 당시 사용한 원문 인용과 chunk/document ID·버전·점수·서비스/시설 ID·조회시각을 스냅샷으로 보관 |

`rag_documents.section`은 summary/target/criteria/benefit/apply/facility다. source는 central/local/provider/facility/meal. 도구에 없는 원문은 생성하지 않는다. 지원 대상 원문이 없으면 target 청크도 만들지 않고 eligibility=null을 유지한다. 문서의 현재 버전은 active이며, 같은 대상·section의 active 버전이 하나만 있도록 부분 UNIQUE 인덱스를 추가한다. 서비스 키와 시설 키의 인덱스는 분리한다.

검색 메타데이터가 필요하면 FK로 원천 테이블에서 얻는다. 캐시 새로고침 시 기존 서비스 ID·시설 ID는 바꾸지 않는다. 원문 hash가 같으면 새 문서/청크를 중복 생성하지 않고 조회 메타데이터를 갱신한다. 내용이 바뀌면 기존 버전을 비활성화하고 새 버전과 청크를 한 트랜잭션으로 넣는다. 과거 내용으로 되돌아오면 같은 hash의 문서를 재활성화한다.

`content_hash`는 정규화한 원문, `document_version`은 원문 hash+chunker/tokenizer 버전에서 결정한다. `corpus_hash`는 검색 범위 내 active 문서의 ID/hash/version을 정렬해 계산한다. fetched_at·cache도 추천 재사용 입력 hash에 포함해 화면의 출처가 낡지 않게 한다.

## 5. RAG 저장·검색 계약

### 수집과 청크

1. 공공 API 응답을 welfare_services·places에 upsert한다. API 키가 붙은 URL은 버린다.
2. 서비스별 summary/target/criteria/benefit/apply 원문을 **필드별 문서**로 만든다. 시설은 이름·분류·공개 설명을 facility 문서로 만든다.
3. 청크는 기본 최대 800자, 겹침 100자. 가능한 문단 경계에서 자른다. 규칙은 버전과 함께 저장한다. 원문 인용용 content와 검색 정규화용 tokens를 분리한다.
4. tokens는 공백 토큰과 한글 2·3글자 n-gram을 중복 횟수 포함 배열로 저장한다. 한국어 형태소 분석 패키지는 추가하지 않는다. 토큰 수가 0이면 색인에서 제외하고 원문은 보존한다.
5. content는 원문에서 그대로 자른 문자열이며 Python 문자열 인덱스 기준의 start/end offset으로 재확인한다. HTML을 정제했다면 정제된 원문을 문서 content로 저장하고 그 기준으로 잰다.

### 검색과 생성

1. 대상자의 분석 분류와 facts로 규칙상 설명 가능한 서비스·시설 집합을 먼저 정한다. 실제 이용 중이라 제외된 항목도 이유를 보여 주기 위해 후보 집합에 남긴다.
2. 검색은 그 집합과 지역에 한정한다. 첫 도구 search_welfare_services에서 BM25로 서비스 근거를 검색한다. 상세 도구 get_service_detail은 선택된 ID의 원문만 반환한다. 시설은 search_nearby_places에서 거리 기준으로 조회한다. 공개 도구 수는 기존 3종이다.
3. 검색어는 분류·지원 방향·규칙의 키워드로 구성한다. question은 이미 정해진 후보 안에서 추가 근거를 검색하는 데만 사용하고 후보 ID·그룹·시설 거리순을 바꾸지 않는다.
4. BM25는 k1=1.5, b=0.75, 설명용 top_k=8, 동점은 document_id/ordinal로 정한다. 원문 근거가 0개면 그 사실을 기록하고 LLM 호출을 생략한다. BM25 0점 청크를 검색 성공처럼 넣지 않는다.
5. RAG 검색 순위는 LLM에 줄 근거의 순서다. 화면의 규칙별 서비스 순서, first/check/excluded, 시설 거리순은 바꾸지 않는다. 제외된 항목을 LLM이 다시 권할 수 없다.
6. LLM은 입력한 청크 ID를 근거로 answer·이유·질문을 생성한다. 존재하지 않는 청크 ID, 다른 서비스의 청크, 인용되지 않은 사실은 버린다. 공개 API 응답은 기존 cited_from과 ID를 유지하고, 상세 청크 근거는 rag_retrievals에 저장한다.
7. 검색한 원문 안의 지시문은 데이터로만 다룬다. 공공 원문에 들어 있는 '이전 지시를 무시하라' 같은 문자열이 도구 실행이나 후보 변경을 일으켜서는 안 된다.
8. agent_runs와 rag_retrievals는 같은 트랜잭션으로 저장한다. 원격 LLM을 기다리는 동안 DB 행 잠금이나 열린 쓰기 트랜잭션을 유지하지 않는다. 생성 후 케이스 종결 여부와 입력 버전·동의를 다시 확인하고 바뀌었으면 결과를 저장하지 않고 재조회/충돌로 처리한다.

개인 프로필·보호자 메모·상담·사업계획서는 코퍼스로 저장하지 않는다. query에는 비식별 분류와 키워드만 저장한다. 외부 LLM에도 이름·연락처·정확한 좌표는 보내지 않는다.

## 5-1. updated_at과 수집 품질

- 위 테이블에 명시한 updated_at은 timestamptz NOT NULL DEFAULT now()다. 원문 조회시각 fetched_at, 사건시각 occurred_at, 수신시각 received_at과 구분한다.
- B01이 공통 BEFORE UPDATE 트리거를 만든다. updated_at을 제외한 실제 컬럼이 변경될 때만 statement_timestamp()로 갱신한다. 같은 값을 재저장하는 no-op UPDATE는 시각을 바꾸지 않는다. 클라이언트가 수정시각을 임의로 지정하지 못하게 한다.
- consents·access_logs·ingest_receipts·gait_profiles·step_cycles·care_scores·consults·elder_reports·case_events·rag_chunks·rag_retrievals는 원칙적으로 추가 기록 방식이다. 사건/생성시각을 사용하며 일괄 updated_at을 강제하지 않는다. gait_batches는 processed_at으로 처리 완료를 기록한다.
- 이번 API에는 updated_since나 수정시각 cursor를 추가하지 않는다. 기존 폴링과 응답 JSON을 유지한다. updated_at 하나만으로 누락 없는 변경 스트림을 보장한다고 설명하지 않는다.
- 수집 품질은 기존 daily_metrics.wear_min·valid·missing_reason으로 관리한다. coverage_pct는 이번 DB/API에 추가하지 않는다. 자세한 계산·결측 규칙은 [수집 품질 계약](data-quality.md)에 있다.
- 위 필드로 기록 부재와 활동 감소를 구분한다. 가상 이력에는 실측 수집 시간·coverage를 지어내지 않는다. 운영용 기대 착용시간이 정해져야 별도 coverage 비율을 설계할 수 있다.

## 6. 원자성·중복·상태 전환

| 동작 | 트랜잭션과 잠금 |
| --- | --- |
| 센서 수신 | 대상자 행 잠금 → 최신 동의 확인 → ingest_receipts INSERT ON CONFLICT → 새 영수증인 경우에만 batch·통계·이벤트 처리. 중복은 부수효과 없음 |
| 케이스 생성 | elders 행 잠금으로 대상자별 직렬화 → event_key 확인 → 열린 케이스 조회/생성 → case_events 저장 → reasons 갱신 → checkin+notification+outbox 저장. 실패하면 모두 롤백 |
| 사건 중복 | event_key는 source+trigger+관측 구간/변화 시작일로 구성. 고유 제약으로 닫힌 케이스의 사건도 중복 차단. JSON reasons만 검색해서 막지 않음 |
| 안부 응답/마감 | 항상 elder → case → checkin 순서로 잠금. 같은 DB 시각으로 마감 판정. 마감 처리가 먼저면 늦은 답으로 한 번만 저장 |
| SOS 60초 중복 | elders 행 잠금 후 최근 sos 조회. 60초 미만이면 같은 보고 반환. 없으면 보고+사건+이관 저장. 동시 두 요청도 한 건 |
| 상담+연계 | case 잠금 후 상담·연계·상태 전환을 한 번에 커밋. 중복 서비스는 기존 연계 사용. 다른 케이스의 consult_id를 붙이지 못하게 서비스 검증 |
| 보호자 신청 요청 | 연결·동의 확인 후 proposed이고 requested_at IS NULL인 행만 조건부 UPDATE. 동시 요청 중 하나만 성공, 나머지는 409 |
| 동의 철회 | elders 잠금 → consent 이력 → 대기 요청 취소/이관. 이후 수집·알림 경로도 같은 잠금 순서로 동의를 확인 |
| Push | notification+outbox는 업무 변경과 함께 커밋. worker가 SKIP LOCKED로 작업을 선점하고 커밋 후 네트워크 전송. 실패해도 업무 상태는 롤백하지 않음 |

외부 Push는 **최소 한 번 전송** 방식이다. 전송 직후 서버가 종료되면 중복 알림 가능성이 있으므로 브라우저 알림 tag에 notification ID를 사용한다. 구독별 결과를 outbox.delivery_state에 subscription ID로 기록하고 실패한 구독만 재시도한다. 한 구독의 실패로 다른 구독의 성공을 실패로 되돌리지 않는다. 같은 notification을 재시도할 수 있으나 exactly-once라고 표현하지 않는다. 동의 철회 후에는 발송 직전 다시 확인해 미발송 작업을 skipped로 처리한다. 이미 전송 중인 외부 요청의 회수는 보장하지 않는다.

case_events가 정규 원장이고 cases.reasons는 기존 프론트 응답을 위한 투영이다. 둘은 같은 트랜잭션에서 갱신하고 API는 기존 [{trigger,at,key,text}]를 반환한다.

종결은 후보 사건과 별개다. false_alarm/no_need로 닫으면 outcome=null을 유지한다. 상담 중 명시 종결은 linked/stable/declined 중 하나다. closed_at과 status의 정합성은 CHECK로 막는다. consulting 상태는 checkin 마감/응답으로 checking이나 escalated로 되돌리지 않는다. SOS 이관 사유는 뒤늦은 no_answer로 덮지 않는다.

## 7. 출처와 조회용 투영

- baselines·care_scores에 source를 추가해 실측과 재생이 같은 개인 기준선에 섞이지 않게 한다.
- 기존 API에 source 선택 매개변수를 새로 넣지 않는다. 실행 중 replay가 있으면 replay, 없으면 실측 기기/기록이 있으면 slipper, 없으면 과거 replay 기록, 마지막으로 is_demo의 virtual을 택한다. 모두 없으면 선택 출처도 null이다. 실측이 stale이라는 이유로 다음 출처로 갈아타지 않는다. 재생 전용 대상자는 stop 뒤에도 과거 replay 지표를 볼 수 있다.
- 가상 대상자에는 실측을 넣지 않고, 실측 시연자는 virtual 일별 이력을 넣지 않는다. 동시에 출처가 여러 개면 최신 계산 시각으로 무작위 선택하지 않는다.
- 목록의 care_score·trend, 상세 baseline·daily, score는 모두 같은 선택 출처를 사용한다. 이 함수는 B02의 collection_status와 함께 한 곳에 둔다.
- last_report·sos.seen·open_case_id·activity·distance_m·next_action·next_date는 별도 중복 컬럼을 만들지 않고 원장 테이블에서 계산한다. 자주 읽는 latest 조회는 시각+id로 결정한다.
- guardian 응답에는 steps·score·상담·좌표를 SELECT해서 그대로 내보내지 않는다. 역할별 명시 필드 투영을 둔다.
- last_report는 KST 오늘의 최신 일반 보고다. 미확인 SOS는 날짜가 바뀌어도 유지하고, 확인된 과거 SOS는 당일 표시 요구와 구분한다. 이 규칙은 P22의 '오늘 것만'보다 API 명세의 미확인 SOS 유지 규칙을 우선한다.
- missing_reason을 남기고 기록 부재는 null로 반환한다. 보폭은 DB 컬럼을 새로 만들지 않고 API에서 항상 null/unverified로 투영한다.

## 8. 재시작·보관·삭제

- 재시작 직후 overdue checkins와 미발송 outbox를 처리한다. 만료 작업은 브라우저 폴링에 의존하지 않는다.
- replay의 running demo_runs는 재시작 시 stopped로 닫는다. timeline도 stopped로 닫고 공개된 일별 기록·발생한 사건은 유지한다. 재실행은 초기화 후 수행한다. 중지된 상태의 day와 virtual_date는 조회 가능하다.
- gait_batches는 통계 변환이 커밋된 뒤 6시간 보관한다. 변환 실패 원문은 자동 삭제 대상에서 제외해야 하므로 **processed_at timestamptz nullable**을 추가하고 `processed_at IS NOT NULL AND received_at < cutoff`만 삭제한다. 표의 batch 컬럼에 이 컬럼을 포함한다.
- 원시 묶음을 삭제해도 ingest_receipts는 유지한다. receipt와 batch·통계는 같은 트랜잭션으로 저장하므로 처리 실패 시 receipt도 롤백된다. 6시간 후 같은 boot/seq가 다시 와도 duplicate=true이고 통계를 다시 더하지 않는다. 영수증 보관 종료는 기기 재등록·시연 전체 파기 정책과 함께 별도로 정한다. 키 3개와 시각만 남기는 비용도 배포 DB 용량 평가에 포함한다.
- case_events, 상담·연계, 동의·접근 기록, 추천 근거는 시연 중 임의 TTL로 지우지 않는다.
- raw 삭제는 집계·동의·업무 기록을 삭제하지 않는다. 기기 키 갱신은 device 행 삭제 대신 key_hash 갱신으로 처리한다. 분석·업무·근거 FK는 기본 RESTRICT/NO ACTION으로 두고 일반 API에서 연쇄 삭제하지 않는다. 명시적 demo 초기화만 자식부터 삭제한다.
- demo 초기화는 명시적 is_demo 범위만 대상으로 하며 FK 역순으로 자식부터 지운다. 실측 시연자의 걸음·프로필은 보존한다. 공개 코퍼스와 원천 캐시는 초기화하지 않는다.
- 동의 철회는 기존 기록 삭제와 다르다. 기존 개인정보 보관·파기 기간은 운영 전 별도 결정이며 이 설계에서 법정 기간을 지어내지 않는다.

## 9. 마이그레이션과 시드

| 파일 | 책임 |
| --- | --- |
| `server/migrations/001_init.sql` | 기존 25개+ingest_receipts, source·학습 PK·processed_at·checkin elder_id·notifications dedup_key·업무 updated_at/공통 트리거 포함 |
| `server/migrations/002_workflow.sql` | case_events, demo_runs, notification_outbox와 업무 제약/인덱스 |
| `server/migrations/003_rag.sql` | rag_documents, rag_chunks, rag_retrievals, 문서 버전 고유 제약 |
| `server/app/core/migrate.py` | schema_migrations(version,checksum,applied_at), advisory lock, 버전별 트랜잭션. 적용한 파일 checksum이 바뀌면 실패 |
| `server/app/seed.py` | 프론트 문서의 7계정, 대상자 9명, 연결·동의·기기. 반복 실행 안전 |

지금 server/가 없는 빈 DB 기준이다. 기존 001이 이미 다른 환경에서 적용됐다면 내용을 고치지 않고 후속 ALTER 마이그레이션으로 같은 결과를 만든다. 첫 구현은 care_app의 빈 스키마와 재실행을 검증하고, 기존 배포 DB 업그레이드는 환경을 확인한 뒤 수행한다. 실제 배포 DB를 drop/reset하지 않는다.

DEMO_PASSWORD와 기기 키는 환경변수에서 읽고 해시만 저장한다. 시드에서 public 원문 데이터는 sample, 가상 보행은 virtual로 분리한다. 9번 시연자의 가짜 1,240걸음과 mock FSR을 실제 DB 실측으로 넣지 않는다. 물리 입력 전에는 데이터가 없는 것이 정상이다.

B의 목표는 평소 4,000걸음, 공개 1,900→1,850, 첫날 변화 없음, 둘째 날 sudden_drop, demo-1 점수 76/watch다. 예전 작업서의 '80점 초과'를 정답으로 쓰지 않는다. 점수는 B05가 계산하고 B01은 점수를 하드코딩하지 않는다.

## 10. 프론트 요구사항 추적

| 화면 계약 | DB 근거 | 담당 모듈 |
| --- | --- | --- |
| 로그인·내 연결 대상자 | users, guardians, elders | B01/B02 |
| 오늘 목록·동별 집계·상세·기준선·실시간 | elders, devices, daily_metrics, baselines, care_scores, gait_profiles | B02/B05 |
| 자동 안부·마감·늦은 답·이관 | cases, case_events, checkins | B03 |
| 상담·연계·재연락·신청 요청 | consults, service_links | B04 |
| 상태 6개·긴급 도움·미확인 SOS | elder_reports, cases, case_events | B03/B04 |
| 공공데이터 출처·거리·확인 필요 | welfare_services, places, cache_status | B06 |
| RAG 추천·인용·마지막 실행 | rag_documents, rag_chunks, rag_retrievals, agent_runs | B06 |
| 초기화·압축·재생·알림 | demo_runs, notifications, notification_outbox, push_subscriptions | B07 |

## 11. 구현 후 반드시 검증할 것

1. 빈 care_app 스키마에서 32개 업무 테이블+schema_migrations 생성, 두 번째 실행 무변경. 관리 스키마 무변경.
2. FK·CHECK·부분 UNIQUE를 실제 PostgreSQL에서 검증. SQLite로 대체하지 않는다.
3. 동일 대상자의 동시 케이스 생성은 하나, 닫힌 케이스의 event_key도 다시 생성되지 않음.
4. 동일 boot/seq 동시 수신·원시 TTL 후 재전송과 동일 SOS 동시 요청에 중복 부수효과 없음.
5. 안부 응답과 timeout 경쟁에서 정규 응답/늦은 답 중 정해진 하나만 적용.
6. 출처가 다른 기준선·점수 독립, 10초/30초 개인 프로필 공존.
7. 상담+연계 실패 시 전체 롤백, 같은 서비스 중복 연계 없음.
8. corpus 동일 원문 재색인 무증가, 원문 변경 시 새 버전, 과거 retrieval 원문 유지.
9. 다른 서비스 청크 인용·근거 없는 생성 차단, 개인정보가 코퍼스/query에 없음.
10. outbox 실패와 재시작에서도 앱 안 알림·케이스는 남고, 철회한 보호자에게 새 Push를 시도하지 않음.
11. 업무 변경만 updated_at 갱신, no-op UPDATE는 유지, 기존 응답 JSON·폴링 계약은 유지.
12. care_app 외부의 Supabase 관리 객체를 건드리지 않고 브라우저 역할의 직접 DB 접근은 차단.

실제 DB 연결과 실행 검증은 아직 수행하지 않았다. 위 항목은 DeepSeek 구현 세션의 인수 기준이다.
