# B02. 대상자·프론트 조회 API

상태: 문서 준비, 구현 전. 이 문서와 짝 프롬프트는 DeepSeek 개발 세션 한 개의 범위다.

## 확정 방향 v3

- DB는 **Supabase PostgreSQL**, API는 FastAPI다. DB는 care_app 스키마에 두고 브라우저는 기존 /api/v1만 호출한다. Supabase Auth·Realtime·브라우저 DB 직접 호출을 추가하지 않는다.
- 기존 4역할·API 필드·보호자 우선·50Hz 입력·source 분리·늦은 답 보존을 유지한다. 가입·초대 코드·기관 관리·증분 조회 API는 이번 범위에 없다.
- 업무 테이블의 updated_at은 DB 공통 트리거가 관리한다. 공개 응답에 새 필드를 임의로 추가하지 않는다. 수집 품질은 wear_min/valid/missing_reason을 쓰고 coverage_pct는 보류한다.
- 공통 판단 근거는 `docs/backend/decisions.md`, 수집 품질은 `docs/backend/data-quality.md`다. 업무 테이블은 32개이며 구현은 DB 검증→업무 흐름→RAG→복구·통합 순서로 나눠 검증한다.

## 목표와 선행 조건

프론트 문서가 요구하는 대상자·프론트 조회 API를 실제 PostgreSQL 기반으로 구현한다.

선행 조건: B01. 지표·케이스가 아직 없을 때는 null/빈 목록을 반환하며 B05/B03 연결 뒤 다시 검증한다.

공통 계약: [백엔드 안내](../README.md), [DB 설계](../database-design.md). API의 세부 JSON은 `docs/api-db-spec.md`를 읽고 그대로 쓴다. 현재 시험용 web 구현에 맞춰 최신 문서를 되돌리지 않는다.

## 먼저 읽을 것

- `docs/prompts/P11-web-worker.md`
- `docs/prompts/P21-web-plan-data.md`
- `docs/prompts/P22-web-plan-family.md`
- `docs/prompts/P23-web-plan-worker.md`
- `docs/features/02-worker-elders.md, 03-worker-detail.md, 07-worker-map.md, 08-guardian-app.md, 09-elder-app.md`
- `docs/api-db-spec.md의 대상자·내 정보·동별 집계 응답`

## 파일 소유권

수정 가능: server/app/elders/**, server/tests/test_elders.py, server/tests/test_front_contract.py

범위 밖의 파일이나 API 변경이 필요하면 임의로 변경하지 않고 원인과 필요한 변경을 보고한다. 다른 세션의 변경은 되돌리지 않는다. 전체 공통 파일은 B01만 소유하고 다른 모듈은 자기 경로에 router.py/jobs.py를 추가한다.

## API 책임

모든 경로 앞에 `/api/v1`이 붙는다. 아래의 경로와 역할·필드는 명세를 따른다.

- `GET /elders`
- `GET /elders/{id}`
- `GET /map/risk`
- `GET /me/today`
- `GET /me/elders`

## 구현 순서

1. collection_status(conn,elder_id)와 selected_source(conn,elder_id)를 한 곳에서 구현한다. withdrawn/virtual/none/ok/stale과 최근 수신 시각을 판정한다. 가상 기록을 통신 끊김으로 보지 않는다.
2. 출처 선택은 DB 설계 7장 기준이다. 목록·일별·점수·기준선이 같은 선택 출처를 쓰도록 B05가 호출할 함수를 제공한다. 수신이 끊겼다고 다른 출처로 자동 교체하지 않는다.
3. 목록은 담당·지역 필터, 기본 50개와 cursor, 미확인 SOS 우선→점수 내림차순→id로 결정한다. 점수·기기가 없으면 null과 이유를 주고 값이나 received_at을 조작하지 않는다.
4. 상세는 동의·보호자 관계·가상 이력·open_case_id·last_report·sos를 명세대로 제공하고 access_logs를 남긴다. 정확한 위치나 연락처를 추가하지 않는다.
5. 보호자 /me/elders는 연결과 guardian_alert 동의를 확인하고 activity/source/last_recorded_at/last_report/sos만 투영한다. 점수·걸음 수·상담을 응답에 넣지 않는다.
6. 어르신 /me/today는 자기 오늘(KST) 걸음·좌우 연결 상태·대기 안부·last_report를 준다. 등록하지 않은 발은 null, 수신 끊긴 발은 false로 구분한다.
7. 동별 집계는 수집 상태 ok/virtual이고 점수가 있는 대상자만 high/watch/low에 센다. 나머지는 unscored에만 센다. lat/lng는 동 중심이고 개인 위치가 아니다.
8. last_report는 오늘 일반 상태, SOS는 미확인일 때 날짜가 바뀌어도 유지한다. 같은 시각의 최신 행은 id로 결정한다. case consulting/closed가 되면 sos.seen=true다.

### v3 추가 구현·검증

- updated_at을 응답에 임의 노출하거나 updated_since를 새로 받지 않는다. 기존 전체 폴링·정렬·역할별 필드 투영을 유지한다.
- `docs/backend/data-quality.md`에 따라 수집 끊김·하루 유효성·가상 이력을 구분한다. coverage_pct를 지어내지 않는다.

## 인수 기준

- [ ] 남의 대상자는 목록에 없고 직접 조회는 403, 보호자에게 worker 필드가 섞이지 않는다.
- [ ] 기록 없는 날과 점수 없음은 null이며, virtual을 stale로 처리하지 않는다.
- [ ] 동별 모든 집계의 합은 목록 대상자 수와 같고 stale 점수가 high에 포함되지 않는다.
- [ ] SOS 우선 정렬과 날짜 경계·동의 철회·학습 전 응답을 프론트 계약 테스트로 검증한다.

## 확인 명령

작업 디렉터리는 server/다. 실제 PostgreSQL TEST_DATABASE_URL을 사용하고 테스트 스키마를 분리한다.

```bash
python -m pytest tests/test_elders.py tests/test_front_contract.py -q
python -m compileall -q app
```

테스트가 실패하면 구현을 수정한다. DB나 선행 모듈이 없으면 통과라고 쓰지 않는다. 실제 출력·실행하지 못한 검증을 보고한다. DB/환경이 없을 때는 준비 가능한 테스트와 구현을 남기되 통합 완료는 주장하지 않는다.

## 제외 범위

지표 계산·상태 보고 저장·동의 변경·추천·지도 타일·프론트 코드 수정.

## 전달할 프롬프트

[DeepSeek용 B02](../../prompts/backend/B02-elder-queries.md). 파일 전체를 별도 세션에 전달한다. 보낸 뒤에는 원문을 수정하지 않고 수정 프롬프트를 새 파일로 기록한다.
