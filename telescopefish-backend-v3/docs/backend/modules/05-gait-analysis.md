# B05. 보행 수신·개인 학습·지표·점수

상태: 문서 준비, 구현 전. 이 문서와 짝 프롬프트는 DeepSeek 개발 세션 한 개의 범위다.

## 확정 방향 v3

- DB는 **Supabase PostgreSQL**, API는 FastAPI다. DB는 care_app 스키마에 두고 브라우저는 기존 /api/v1만 호출한다. Supabase Auth·Realtime·브라우저 DB 직접 호출을 추가하지 않는다.
- 기존 4역할·API 필드·보호자 우선·50Hz 입력·source 분리·늦은 답 보존을 유지한다. 가입·초대 코드·기관 관리·증분 조회 API는 이번 범위에 없다.
- 업무 테이블의 updated_at은 DB 공통 트리거가 관리한다. 공개 응답에 새 필드를 임의로 추가하지 않는다. 수집 품질은 wear_min/valid/missing_reason을 쓰고 coverage_pct는 보류한다.
- 공통 판단 근거는 `docs/backend/decisions.md`, 수집 품질은 `docs/backend/data-quality.md`다. 업무 테이블은 32개이며 구현은 DB 검증→업무 흐름→RAG→복구·통합 순서로 나눠 검증한다.

## 목표와 선행 조건

프론트 문서가 요구하는 보행 수신·개인 학습·지표·점수를 실제 PostgreSQL 기반으로 구현한다.

선행 조건: B01, B02, B03. 날씨는 B06 전에는 fixture로 검증하고 실제 환경 점수는 연결 뒤 재확인한다.

공통 계약: [백엔드 안내](../README.md), [DB 설계](../database-design.md). API의 세부 JSON은 `docs/api-db-spec.md`를 읽고 그대로 쓴다. 현재 시험용 web 구현에 맞춰 최신 문서를 되돌리지 않는다.

## 먼저 읽을 것

- `docs/gait-signals.md 전체`
- `docs/prompts/P05-server-ingest.md, P06-server-personal-gait.md, P07-server-metrics.md`
- `docs/prompts/P11-web-worker.md의 실시간·평소 비교`
- `docs/prompts/P23-web-plan-worker.md의 하중 비율`
- `docs/web-mock-data.md 3~5장`
- `docs/api-db-spec.md의 입력·metrics·score·gait-profile`

## 파일 소유권

수정 가능: server/app/ingest/**, server/app/analysis/**, server/tests/test_ingest.py, server/tests/test_analysis.py, server/tools/send_fake_batches.py

범위 밖의 파일이나 API 변경이 필요하면 임의로 변경하지 않고 원인과 필요한 변경을 보고한다. 다른 세션의 변경은 되돌리지 않는다. 전체 공통 파일은 B01만 소유하고 다른 모듈은 자기 경로에 router.py/jobs.py를 추가한다.

## API 책임

모든 경로 앞에 `/api/v1`이 붙는다. 아래의 경로와 역할·필드는 명세를 따른다.

- `POST /ingest/batch`
- `GET /elders/{id}/live`
- `GET /elders/{id}/metrics/daily`
- `GET /elders/{id}/metrics/hourly`
- `GET /elders/{id}/score`
- `GET /elders/{id}/gait-profile`
- `PUT /elders/{id}/gait-profile`

## 구현 순서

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

### v3 추가 구현·검증

- `docs/backend/data-quality.md`를 필수로 읽고 wear_min 합집합·60분 demo-1 유효일·partial_wear/partial_data·virtual 예외 테스트를 구현한다.
- daily_metrics/minute_stats/baselines upsert가 실질적으로 바뀐 경우에만 updated_at이 갱신되는지 확인한다. care_scores는 계산 이력을 추가한다.
- 64Hz로 바꾸거나 원시 저장을 없애지 않는다. 원시는 처리 후6시간, receipt는 별도로 유지한다.

## 인수 기준

- [ ] 인증·철회·중복·수신 동시성·TTL 후 재전송·원시 null·한 발 끊김을 검증한다.
- [ ] 정상/달라짐/미확인, 학습 전, 같은 버전 10/30초 공존, 자세 이상 오탐 억제를 검증한다.
- [ ] 5일 미만 forming, 평탄 stable, 하루 하락 미확정, 이틀 급락 확정, 점진 하락을 검증한다.
- [ ] 같은 대상자의 slipper/replay/virtual 데이터가 기준선·점수에 섞이지 않는다.
- [ ] 급락/자세 이상→케이스→자동 보호자 요청까지 실제 서비스 호출로 검증한다.

## 확인 명령

작업 디렉터리는 server/다. 실제 PostgreSQL TEST_DATABASE_URL을 사용하고 테스트 스키마를 분리한다.

```bash
python -m pytest tests/test_ingest.py tests/test_analysis.py tests/test_cases.py -q
python -m compileall -q app
```

테스트가 실패하면 구현을 수정한다. DB나 선행 모듈이 없으면 통과라고 쓰지 않는다. 실제 출력·실행하지 못한 검증을 보고한다. DB/환경이 없을 때는 준비 가능한 테스트와 구현을 남기되 통합 완료는 주장하지 않는다.

## 제외 범위

펌웨어 작성, 공개 기록 다운로드·재생, 공공데이터 API 연동, 질환·낙상 진단.

## 전달할 프롬프트

[DeepSeek용 B05](../../prompts/backend/B05-gait-analysis.md). 파일 전체를 별도 세션에 전달한다. 보낸 뒤에는 원문을 수정하지 않고 수정 프롬프트를 새 파일로 기록한다.
