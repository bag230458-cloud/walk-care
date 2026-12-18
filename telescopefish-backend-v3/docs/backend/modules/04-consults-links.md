# B04. 상담·서비스 연계·보호자 신청 요청

상태: 문서 준비, 구현 전. 이 문서와 짝 프롬프트는 DeepSeek 개발 세션 한 개의 범위다.

## 확정 방향 v3

- DB는 **Supabase PostgreSQL**, API는 FastAPI다. DB는 care_app 스키마에 두고 브라우저는 기존 /api/v1만 호출한다. Supabase Auth·Realtime·브라우저 DB 직접 호출을 추가하지 않는다.
- 기존 4역할·API 필드·보호자 우선·50Hz 입력·source 분리·늦은 답 보존을 유지한다. 가입·초대 코드·기관 관리·증분 조회 API는 이번 범위에 없다.
- 업무 테이블의 updated_at은 DB 공통 트리거가 관리한다. 공개 응답에 새 필드를 임의로 추가하지 않는다. 수집 품질은 wear_min/valid/missing_reason을 쓰고 coverage_pct는 보류한다.
- 공통 판단 근거는 `docs/backend/decisions.md`, 수집 품질은 `docs/backend/data-quality.md`다. 업무 테이블은 32개이며 구현은 DB 검증→업무 흐름→RAG→복구·통합 순서로 나눠 검증한다.

## 목표와 선행 조건

프론트 문서가 요구하는 상담·서비스 연계·보호자 신청 요청를 실제 PostgreSQL 기반으로 구현한다.

선행 조건: B01, B03, B06. B06이 없으면 공공 캐시 fixture로 단위 검증만 가능하며 통합 완료로 보고하지 않는다.

공통 계약: [백엔드 안내](../README.md), [DB 설계](../database-design.md). API의 세부 JSON은 `docs/api-db-spec.md`를 읽고 그대로 쓴다. 현재 시험용 web 구현에 맞춰 최신 문서를 되돌리지 않는다.

## 먼저 읽을 것

- `docs/prompts/P15-web-cases.md의 상담·종결`
- `docs/prompts/P21-web-plan-data.md의 신청 요청`
- `docs/prompts/P22-web-plan-family.md의 제안받은 지원`
- `docs/prompts/P24-web-plan-cases.md의 연계 진행`
- `docs/features/06-worker-consult.md`
- `docs/api-db-spec.md의 상담·service-links·me/services`

## 파일 소유권

수정 가능: server/app/consults/**, server/app/cases/router.py(종결 위임 연결만), server/app/cases/service.py(종결 위임·조회 집계 연결만), server/tests/test_consults.py, server/tests/test_service_requests.py

범위 밖의 파일이나 API 변경이 필요하면 임의로 변경하지 않고 원인과 필요한 변경을 보고한다. 다른 세션의 변경은 되돌리지 않는다. 전체 공통 파일은 B01만 소유하고 다른 모듈은 자기 경로에 router.py/jobs.py를 추가한다.

## API 책임

모든 경로 앞에 `/api/v1`이 붙는다. 아래의 경로와 역할·필드는 명세를 따른다.

- `GET /cases/{id}/consults`
- `POST /cases/{id}/consults`
- `PATCH /service-links/{id}`
- `PATCH /cases/{id} {status:"closed",outcome}`
- `GET /me/services`
- `POST /me/services/{link_id}/request`

## 구현 순서

1. 상담과 선택한 서비스·시설 연계를 한 트랜잭션으로 저장한다. source+service_id 또는 place_id를 실제 캐시와 대조하고 meal도 허용한다. summary는 필수, link인데 선택 항목이 없으면 400, 과거 next_date는 400이다.
2. 케이스 안의 같은 서비스/시설은 기존 service_link를 사용한다. 상담 이력은 각각 보존하고 기존 연계의 진행 상태·requested_at을 초기화하지 않는다.
3. F3 전환 proposed→applied/rejected, applied→linked/rejected, linked→applied, rejected→proposed만 허용한다. 종결한 케이스의 변경은 409다.
4. false_alarm/no_need는 closed와 outcome:null, link/monitor는 consulting이다. 명시 종결은 consulting에서만 받고 outcome은 linked/stable/declined 중 하나다. 대기 요청을 cancelled로 닫고 cases의 공통 상태 함수를 사용한다.
5. GET /cases의 next_action/next_date는 최신 상담 기준, 상세는 상담 오래된 순·service_links와 requested_at을 준다. 담당자 밖의 기록을 노출하지 않는다.
6. 보호자에게는 연결되고 guardian_alert가 동의된 대상자의 제안 지원만 준다. 대상자별 가장 최근 케이스(opened_at,id 기준)의 제안은 종결돼도 보인다. 상담 원문을 주지 않는다.
7. 신청 요청은 proposed이면서 requested_at이 null인 행만 조건부 UPDATE한다. 두 번 누르거나 동시 요청이면 하나만 성공하고 나머지는 409다. 실제 기관 신청이나 상태 applied 전환은 하지 않는다.
8. 서비스 설명과 링크는 공공 캐시에서 읽고 시설에 없으면 null이다. requested_at은 복지사가 진행 상태를 바꿔도 유지한다.

### v3 추가 구현·검증

- 서비스 신청은 기존 service_links.requested_at에 기록한다. service_requests·문자열 이름 기반 중복 원장을 추가하지 않는다.
- 연계 상태 변경과 신청 요청 뒤 updated_at이 변하고, no-op 재저장이 수정시각을 바꾸지 않는지 확인한다. 의미상 중복 신청은 기존처럼409다.

## 인수 기준

- [ ] 상담 도중 연계 삽입이 실패하면 상담과 상태 변경까지 모두 롤백된다.
- [ ] 일반 서비스와 meal 저장·중복 연계·진행 상태 유지·금지 전환을 검증한다.
- [ ] 상담→보호자 조회→신청 요청→복지사 requested_at 확인 흐름이 DB에 남는다.
- [ ] 다른 보호자 접근은 403, 이중 신청은 409, 종결 뒤 이력은 읽을 수 있다.

## 확인 명령

작업 디렉터리는 server/다. 실제 PostgreSQL TEST_DATABASE_URL을 사용하고 테스트 스키마를 분리한다.

```bash
python -m pytest tests/test_consults.py tests/test_service_requests.py tests/test_cases.py -q
python -m compileall -q app
```

테스트가 실패하면 구현을 수정한다. DB나 선행 모듈이 없으면 통과라고 쓰지 않는다. 실제 출력·실행하지 못한 검증을 보고한다. DB/환경이 없을 때는 준비 가능한 테스트와 구현을 남기되 통합 완료는 주장하지 않는다.

## 제외 범위

기관 실신청, 재학습, 프론트 변경, 추천 모델 개발.

## 전달할 프롬프트

[DeepSeek용 B04](../../prompts/backend/B04-consults-links.md). 파일 전체를 별도 세션에 전달한다. 보낸 뒤에는 원문을 수정하지 않고 수정 프롬프트를 새 파일로 기록한다.
