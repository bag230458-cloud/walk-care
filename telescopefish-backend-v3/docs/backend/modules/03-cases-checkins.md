# B03. 케이스·안부·자동 이관·긴급 요청

상태: 문서 준비, 구현 전. 이 문서와 짝 프롬프트는 DeepSeek 개발 세션 한 개의 범위다.

## 확정 방향 v3

- DB는 **Supabase PostgreSQL**, API는 FastAPI다. DB는 care_app 스키마에 두고 브라우저는 기존 /api/v1만 호출한다. Supabase Auth·Realtime·브라우저 DB 직접 호출을 추가하지 않는다.
- 기존 4역할·API 필드·보호자 우선·50Hz 입력·source 분리·늦은 답 보존을 유지한다. 가입·초대 코드·기관 관리·증분 조회 API는 이번 범위에 없다.
- 업무 테이블의 updated_at은 DB 공통 트리거가 관리한다. 공개 응답에 새 필드를 임의로 추가하지 않는다. 수집 품질은 wear_min/valid/missing_reason을 쓰고 coverage_pct는 보류한다.
- 공통 판단 근거는 `docs/backend/decisions.md`, 수집 품질은 `docs/backend/data-quality.md`다. 업무 테이블은 32개이며 구현은 DB 검증→업무 흐름→RAG→복구·통합 순서로 나눠 검증한다.

## 목표와 선행 조건

프론트 문서가 요구하는 케이스·안부·자동 이관·긴급 요청를 실제 PostgreSQL 기반으로 구현한다.

선행 조건: B01, B02. 알림은 B01 공통 인터페이스를 테스트에서 대체하고 B07에서 실제 연결한다.

공통 계약: [백엔드 안내](../README.md), [DB 설계](../database-design.md). API의 세부 JSON은 `docs/api-db-spec.md`를 읽고 그대로 쓴다. 현재 시험용 web 구현에 맞춰 최신 문서를 되돌리지 않는다.

## 먼저 읽을 것

- `docs/prompts/P10-web-family.md`
- `docs/prompts/P15-web-cases.md의 케이스·안부`
- `docs/prompts/P21-web-plan-data.md의 SOS`
- `docs/prompts/P24-web-plan-cases.md의 긴급 케이스`
- `docs/gait-signals.md 4장`
- `docs/features/04-worker-cases.md, 08-guardian-app.md`
- `docs/api-db-spec.md의 안부·늦은 답·SOS`

## 파일 소유권

수정 가능: server/app/cases/**, server/app/reports/**, server/tests/test_cases.py, server/tests/test_reports.py

범위 밖의 파일이나 API 변경이 필요하면 임의로 변경하지 않고 원인과 필요한 변경을 보고한다. 다른 세션의 변경은 되돌리지 않는다. 전체 공통 파일은 B01만 소유하고 다른 모듈은 자기 경로에 router.py/jobs.py를 추가한다.

## API 책임

모든 경로 앞에 `/api/v1`이 붙는다. 아래의 경로와 역할·필드는 명세를 따른다.

- `GET /cases`
- `GET /cases/{id}`
- `PATCH /cases/{id}`
- `POST /cases/{id}/checkins`
- `GET /checkins`
- `POST /checkins/{id}/answer`
- `POST /me/reports`

## 구현 순서

1. ensure_case(conn,elder_id,trigger,score_id=None,event_key=None,text=None)를 기존 인자로 구현한다. elders 잠금과 DB UNIQUE로 열린 케이스 하나만 만들고 case_events로 종결된 사건까지 중복을 막는다. reasons는 같은 트랜잭션에서 투영한다.
2. posture/edge_alert/sudden_drop은 보호자에게 자동 요청한다. gradual_decline/threshold는 후보로 두고 복지사가 요청한다. 점수가 높다고 보호자를 건너뛰지 않는다. 보호자 없음·동의 없음만 이유와 함께 바로 이관한다.
3. checkin의 보호자 선택·연결·200자 메모·deadline_s를 검증한다. 서버 기본 CHECKIN_DEADLINE_S=30, 이미 대기 중이면 409다. consulting을 checking으로 되돌리지 않는다.
4. jobs.py 2초 작업으로 마감 요청을 처리하고 서버 시작 때도 실행한다. 답변 경로도 마감을 재검사한다. 같은 잠금 순서 elder→case→checkin으로 경쟁을 처리한다.
5. needs_help/no_contact는 즉시 escalated, ok는 복지사 확인을 기다린다. 마감 후 응답은 200 status=late로 late_*에 한 번만 저장하고 no_answer와 이관을 되돌리지 않는다.
6. GET /checkins는 미응답 items와 가장 최근 종료 요청 last/can_answer_late를 제공한다. worker 상세에서만 requested_by/late_note 등을 제공한다.
7. POST /me/reports의 일반 상태 6개는 보고만 저장한다. sos는 elders 잠금으로 60초 중복을 막고 즉시 이관한다. 안부를 새로 만들지 않고 기존 요청은 남긴다. consulting은 유지하고 뒤늦은 timeout으로 sos 사유를 덮지 않는다.
8. PATCH의 facts/need_type는 B06 reclassify를 호출한다. 누락 필드는 현재 값 유지, need_type:null을 명시했을 때만 측정 결과로 복귀한다. 종결은 B04 서비스에 위임한다. 미완성 의존 기능을 성공처럼 반환하지 않는다.
9. 상태 변경은 cases.service.transition_case 함수 한 곳으로 모아 B04/B07도 사용하게 한다. 허용되지 않은 전환과 종결한 케이스 수정은 409다.

### v3 추가 구현·검증

- 케이스·응답·이관 변경 뒤 updated_at은 DB가 갱신한다. 마감시각·사건시각과 수정시각을 혼용하지 않는다.
- high_score로 보호자를 건너뛰는 분기를 만들지 않는다. 현재의 no_answer/needs_help/no_contact와 late_* 이름을 유지한다.

## 인수 기준

- [ ] 동시 ensure_case·SOS·정규/마감 응답 경쟁 테스트를 실제 PostgreSQL 독립 연결로 실행한다.
- [ ] 80점 이상도 보호자 먼저, 보호자 없음/동의 없음만 skipped_guardian=true다.
- [ ] 브라우저 요청이 없어도 마감 후 5초 안에 이관되고 늦은 답은 한 번만 저장된다.
- [ ] 일반 보고는 점수·케이스를 바꾸지 않으며 SOS는 60초 중복 없음·미확인 유지·기존 안부 유지다.
- [ ] 남의 요청 조회/응답, 중복 답, 종결 뒤 답은 거부한다.

## 확인 명령

작업 디렉터리는 server/다. 실제 PostgreSQL TEST_DATABASE_URL을 사용하고 테스트 스키마를 분리한다.

```bash
python -m pytest tests/test_cases.py tests/test_reports.py -q
python -m compileall -q app
```

테스트가 실패하면 구현을 수정한다. DB나 선행 모듈이 없으면 통과라고 쓰지 않는다. 실제 출력·실행하지 못한 검증을 보고한다. DB/환경이 없을 때는 준비 가능한 테스트와 구현을 남기되 통합 완료는 주장하지 않는다.

## 제외 범위

상담·연계 실제 저장, LLM·RAG 실제 구현, Push 전송, 프론트 수정.

## 전달할 프롬프트

[DeepSeek용 B03](../../prompts/backend/B03-cases-checkins.md). 파일 전체를 별도 세션에 전달한다. 보낸 뒤에는 원문을 수정하지 않고 수정 프롬프트를 새 파일로 기록한다.
