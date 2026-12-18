# B05. 보행 수신·개인 학습·지표·점수 — DeepSeek 구현 프롬프트

너는 이 저장소의 Python/FastAPI/PostgreSQL 백엔드 개발자다. 이번 세션은 B05 하나만 구현한다. 먼저 `CLAUDE.md`를 끝까지 읽고, `docs/backend/README.md`, `docs/backend/database-design.md`, `docs/backend/modules/05-gait-analysis.md`를 읽는다. 저장소 루트 PDF/HWP와 비공개 계획서는 열거나 외부로 보내지 않는다.

사용자 결정: 현재 시험용 프론트 코드보다 **docs의 최신 프론트 요구사항**을 기준으로 백엔드를 만든다. AI 추천은 공공 원문 검색 기반 RAG다. 기존 API 경로·필드를 임의로 바꾸지 않는다. RAG는 BM25 검색 청크를 실제 LLM 입력에 넣는 것이 필수이며 이 단계에 벡터 DB나 임베딩 API를 추가하지 않는다.

## 확정 방향 v3

- DB는 **Supabase PostgreSQL**, API는 FastAPI다. DB는 care_app 스키마에 두고 브라우저는 기존 /api/v1만 호출한다. Supabase Auth·Realtime·브라우저 DB 직접 호출을 추가하지 않는다.
- 기존 4역할·API 필드·보호자 우선·50Hz 입력·source 분리·늦은 답 보존을 유지한다. 가입·초대 코드·기관 관리·증분 조회 API는 이번 범위에 없다.
- 업무 테이블의 updated_at은 DB 공통 트리거가 관리한다. 공개 응답에 새 필드를 임의로 추가하지 않는다. 수집 품질은 wear_min/valid/missing_reason을 쓰고 coverage_pct는 보류한다.
- 공통 판단 근거는 `docs/backend/decisions.md`, 수집 품질은 `docs/backend/data-quality.md`다. 업무 테이블은 32개이며 구현은 DB 검증→업무 흐름→RAG→복구·통합 순서로 나눠 검증한다.

## 선행 조건

B01, B02, B03. 날씨는 B06 전에는 fixture로 검증하고 실제 환경 점수는 연결 뒤 재확인한다.

선행 테스트와 현재 파일을 먼저 확인한다. 이미 구현된 부분을 덮어쓰지 말고 필요한 차이만 구현한다. 06:00 이후 신규 기능 금지 등 프로젝트 실행 일정에 해당하면 명시적으로 보고하고 구현을 강행하지 않는다. 이 파일은 구현을 실행하라는 요청을 받은 세션에만 전달한다.

## 필수 참고 자료

- `docs/gait-signals.md 전체`
- `docs/prompts/P05-server-ingest.md, P06-server-personal-gait.md, P07-server-metrics.md`
- `docs/prompts/P11-web-worker.md의 실시간·평소 비교`
- `docs/prompts/P23-web-plan-worker.md의 하중 비율`
- `docs/web-mock-data.md 3~5장`
- `docs/api-db-spec.md의 입력·metrics·score·gait-profile`

작업서의 모든 인수 기준까지 읽는다. 문서가 길다는 이유로 mock 데이터를 복사하거나 테스트 없이 끝내지 않는다.

## 수정 가능 범위

server/app/ingest/**, server/app/analysis/**, server/tests/test_ingest.py, server/tests/test_analysis.py, server/tools/send_fake_batches.py

다른 세션도 작업할 수 있으므로 남의 변경을 되돌리지 않는다. 범위 밖의 소스·API 수정이 필요하면 필요한 파일·이유·영향을 보고한다. 프론트 파일은 수정하지 않는다.

## 이번에 만들 것

1. 기기 키→대상자·좌우 확인→동의→ingest_receipts→원시 묶음→통계 순서로 처리한다. 하나의 트랜잭션으로 중복 부수효과를 막는다. 철회 시 stored:false/reason:consent_withdrawn, 중복은 duplicate:true다.
2. 50Hz·배열 9열·값 범위를 검증하고 IMU null을 0으로 바꾸지 않는다. clock:uptime은 수신시각 기준으로 보정한다. 재전송 원문을 새 위험 사건으로 처리하지 않는다.
3. process_batch(conn,elder_id,side,batch,source)는 원시 gait_batches에 쓰지 않고 step_cycles/minute_stats를 만든다. 묶음 경계 주기를 이어 붙이고 좌우 걸음 수·정지 시간의 합산 규칙을 문서화해 두 발을 단순 중복 집계하지 않는다.
4. recent_fsr/recent_raw는 최근 60초를 대상자·출처·발별로 유지한다. /live는 최근 10초와 실제 hz·received_at·deviation을 반환한다. 하중 비율 시각화는 프론트가 하므로 그래프용 값을 임의 정규화하지 않는다.
5. 개인별 10초·30초 median/MAD/floor 프로필을 각각 저장하고 같은 길이의 구간끼리 비교한다. 한 발만 있을 때 가능한 특징만 쓰고 few_steps/no_signal/학습 전을 구분한다. 공개 gait_score 모델은 쓰지 않는다.
6. 자세 이상은 gait-signals 3장 순서 규칙, edge no_motion은 edge_alert로 cases.ensure_case에 연결한다. 원문이 10초보다 늦게 도착하면 즉시 위험 이벤트는 만들지 않는다.
7. KST 분·일 집계→출처별 baselines→care_scores 순서로 계산한다. 과거 최대28유효일·최소5일·MAD 하한·이틀 급락·CUSUM·회복 조건은 gait-signals 그대로다. 오늘 미완료 일자로 급락을 확정하지 않는다.
8. 점수 가중치 40/20/30/10과 weights_version을 저장하고 항목별 근거·누락을 반환한다. docs/tasks/03-analysis.md의 계산식을 사용하되 미확정 운영 임계값은 config.py로 분리하고 demo-1로 표시한다.
9. B 1900/1850의 목표76/watch를 실제 계산으로 검증한다. 정답을 맞추려고 점수를 직접 저장하거나 테스트를 완화하지 않는다. 원천·계산식 충돌이면 차이를 보고한다.
10. 1분 재계산 작업과 변환 완료 후 6시간 원문 정리 작업을 만든다. receipt는 지우지 않는다. 정리 후 과거 중복 재전송도 통계를 늘리지 않아야 한다.

## API

- `POST /ingest/batch`
- `GET /elders/{id}/live`
- `GET /elders/{id}/metrics/daily`
- `GET /elders/{id}/metrics/hourly`
- `GET /elders/{id}/score`
- `GET /elders/{id}/gait-profile`
- `PUT /elders/{id}/gait-profile`

요청과 응답 JSON, null 허용, 역할, 에러, 상태전이는 API 명세에서 직접 확인한다. 목록 기본50개, 공통 error 포맷, KST ISO8601, source 분리, 동의/대상자 접근 확인을 적용한다. 보호자에게 걸음·점수·상담·정확한 위치를 주지 않는다.

### v3 추가 구현·검증

- `docs/backend/data-quality.md`를 필수로 읽고 wear_min 합집합·60분 demo-1 유효일·partial_wear/partial_data·virtual 예외 테스트를 구현한다.
- daily_metrics/minute_stats/baselines upsert가 실질적으로 바뀐 경우에만 updated_at이 갱신되는지 확인한다. care_scores는 계산 이력을 추가한다.
- 64Hz로 바꾸거나 원시 저장을 없애지 않는다. 원시는 처리 후6시간, receipt는 별도로 유지한다.

## 꼭 입증할 결과

- [ ] 인증·철회·중복·수신 동시성·TTL 후 재전송·원시 null·한 발 끊김을 검증한다.
- [ ] 정상/달라짐/미확인, 학습 전, 같은 버전 10/30초 공존, 자세 이상 오탐 억제를 검증한다.
- [ ] 5일 미만 forming, 평탄 stable, 하루 하락 미확정, 이틀 급락 확정, 점진 하락을 검증한다.
- [ ] 같은 대상자의 slipper/replay/virtual 데이터가 기준선·점수에 섞이지 않는다.
- [ ] 급락/자세 이상→케이스→자동 보호자 요청까지 실제 서비스 호출로 검증한다.

## 개발 규칙

- Python, FastAPI, psycopg3, SQL 마이그레이션을 사용한다. ORM과 새 패키지는 임의로 추가하지 않는다. B01은 기존 서버 작업서에서 허용한 FastAPI·uvicorn·psycopg·numpy·httpx·pywebpush 및 테스트 도구만 버전을 고정한다.
- 테스트는 실제 PostgreSQL의 독립 스키마를 사용한다. 외부 API·LLM·Push는 fake로 대체하고 실제 호출 성공이라고 보고하지 않는다.
- 관련 동작을 검증하는 테스트를 만들고 최소 구현→검증 순서로 진행한다. 테스트 기대값을 바꿔 실패를 숨기지 않는다.
- secrets·로그인 비밀번호·원문 사업계획서·실제 대상자 개인정보를 코드나 출력에 넣지 않는다.
- 서브에이전트를 띄우지 않는다. 커밋·푸시하지 않는다. 같은 오류를 두 번 고쳐도 해결하지 못하면 그 오류와 재현 방법을 보고한다.
- 이번 제외 범위: 펌웨어 작성, 공개 기록 다운로드·재생, 공공데이터 API 연동, 질환·낙상 진단.

## 검증과 보고

server/에서 다음을 실행한다.

```bash
python -m pytest tests/test_ingest.py tests/test_analysis.py tests/test_cases.py -q
python -m compileall -q app
```

종료 보고는 한국어로 작성한다: (1) 변경 파일과 기능 (2) DB/API 계약 변경 여부 (3) 실제 검증 출력 (4) fake로 대체한 의존성 (5) 실행하지 못한 검증과 이유 (6) 다음 모듈 연결 지점. 구현하지 않은 경로·실제 장비 검증을 완료했다고 쓰지 않는다.
