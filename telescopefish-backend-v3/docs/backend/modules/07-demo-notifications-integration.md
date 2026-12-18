# B07. 재생·시연·동의·알림·통합

상태: 문서 준비, 구현 전. 이 문서와 짝 프롬프트는 DeepSeek 개발 세션 한 개의 범위다.

## 확정 방향 v3

- DB는 **Supabase PostgreSQL**, API는 FastAPI다. DB는 care_app 스키마에 두고 브라우저는 기존 /api/v1만 호출한다. Supabase Auth·Realtime·브라우저 DB 직접 호출을 추가하지 않는다.
- 기존 4역할·API 필드·보호자 우선·50Hz 입력·source 분리·늦은 답 보존을 유지한다. 가입·초대 코드·기관 관리·증분 조회 API는 이번 범위에 없다.
- 업무 테이블의 updated_at은 DB 공통 트리거가 관리한다. 공개 응답에 새 필드를 임의로 추가하지 않는다. 수집 품질은 wear_min/valid/missing_reason을 쓰고 coverage_pct는 보류한다.
- 공통 판단 근거는 `docs/backend/decisions.md`, 수집 품질은 `docs/backend/data-quality.md`다. 업무 테이블은 32개이며 구현은 DB 검증→업무 흐름→RAG→복구·통합 순서로 나눠 검증한다.

## 목표와 선행 조건

프론트 문서가 요구하는 재생·시연·동의·알림·통합를 실제 PostgreSQL 기반으로 구현한다.

선행 조건: B01~B06. 이 모듈은 재생→동의→알림→통합의 순서로 나눠 완료 증거를 남긴다.

공통 계약: [백엔드 안내](../README.md), [DB 설계](../database-design.md). API의 세부 JSON은 `docs/api-db-spec.md`를 읽고 그대로 쓴다. 현재 시험용 web 구현에 맞춰 최신 문서를 되돌리지 않는다.

## 먼저 읽을 것

- `docs/prompts/P15-web-cases.md의 관리자`
- `docs/prompts/P21-web-plan-data.md`
- `docs/features/01-common.md A3~A5, 10-admin-demo.md`
- `docs/tasks/04-replay.md, 10-notifications.md, 13-integration.md`
- `docs/gait-signals.md 5장`
- `docs/web-mock-data.md 3~8장`
- `docs/api-db-spec.md의 replay/demo/consent/notifications/push`

## 파일 소유권

수정 가능: server/app/replay/**, server/app/demo/**, server/app/notifications/**, server/app/elders/router.py(동의 경로만), server/app/elders/service.py(동의 처리만), server/tests/test_replay.py, server/tests/test_demo.py, server/tests/test_consent.py, server/tests/test_notifications.py, server/tests/test_flow.py, data/demo/**, data/replay/**, data/build_replay.py, render.yaml, server/README.md(실행·배포 절만)

범위 밖의 파일이나 API 변경이 필요하면 임의로 변경하지 않고 원인과 필요한 변경을 보고한다. 다른 세션의 변경은 되돌리지 않는다. 전체 공통 파일은 B01만 소유하고 다른 모듈은 자기 경로에 router.py/jobs.py를 추가한다.

## API 책임

모든 경로 앞에 `/api/v1`이 붙는다. 아래의 경로와 역할·필드는 명세를 따른다.

- `POST /replay/start`
- `POST /replay/stop`
- `GET /replay/status`
- `GET /elders/{id}/heatmap`
- `POST /demo/scenario/main`
- `POST /demo/timeline/start`
- `GET /demo/timeline`
- `PUT /elders/{id}/consent`
- `GET /notifications`
- `POST /notifications/read`
- `GET /push/vapid-public-key`
- `POST /push/subscribe`
- `DELETE /push/subscribe`

## 구현 순서

1. 재생은 실제 제공된 공개 자료의 메타데이터·참여자·센서 방향을 확인하고 공통 process_batch(source=replay)에 입력한다. 원본 없으면 NOT_FOUND와 미검증 항목을 남기고 가짜 히트맵을 만들지 않는다. 구현 테스트는 명확히 표시한 fixture로 수행한다.
2. demo_runs로 재생·압축 실행을 저장한다. 재시작 시 running을 stopped로 바꾸고 기록과 진행일은 남긴다. 재생 stop은 멱등이며 다른 참여자 혼합·중복 시작은 409다.
3. B의 평소28일 뒤 5초/10초에 1900/1850을 공개하고 실제 recompute/ensure_case를 호출한다. virtual 날짜는 checkin 실제 마감시계와 분리한다. 점수76/watch를 시드 하드코딩으로 만들지 않는다.
4. 초기화는 is_demo의 업무 기록과 가상 기록만 삭제/재생성한다. 실측 시연자는 업무 기록만 초기화하고 걸음·프로필은 보존한다. 공공 캐시·RAG 코퍼스는 유지한다.
5. 동의 PUT은 이력을 남기고 다음 수신부터 적용한다. guardian_alert 철회는 대기 요청 취소·이관, 보호자 투영 제외·대기 Push 취소로 연결한다. gait 철회는 신규 측정 중단과 collection.withdrawn을 적용한다.
6. notify()는 업무 트랜잭션 안에서 notifications+outbox를 저장한다. 별도 작업이 커밋된 outbox만 처리한다. 구독별 결과·재시도·발송 전 동의·재시작 회복을 구현하며 404/410 구독은 제거한다.
7. 알림 목록·읽음·VAPID 공개키·구독/해지를 구현한다. VAPID가 없으면 앱 안 알림은 정상이고 Push는 명시적으로 비활성화한다. 위치·의료정보를 알림에 넣지 않는다.
8. 프론트 파일은 변경하지 않는다. 서비스 워커·권한 버튼·Push 구독이 실제 프론트에 없으면 연결에 필요한 파일/API 목록을 보고하고 휴대폰 Push E2E 미검증으로 명시한다.
9. 서버 단일 프로세스, web/dist 정적 제공, /health와 DB 환경변수, 마이그레이션 후 실행하는 배포 설정을 작성한다. 실제 운영 배포나 자격증명 입력은 수행하지 않는다.
10. 전체 API 흐름과 재시작·무응답·늦은 답·SOS·철회·RAG 실패·초기화 반복을 통합 검증한다. 브라우저 없이 API 검증만 했으면 화면 확인 완료라고 보고하지 않는다.

### v3 추가 구현·검증

- 서버 배포 대상은 Render, DB는 Supabase PostgreSQL이다. Render에 새 Postgres를 만드는 설정을 생성하지 않는다. 실제 배포·연결 값 입력은 수행하지 않는다.
- 연결 정보·테스트 스키마·권한 경계를 README에 명시하고, 관리 스키마는 변경하지 않는다. Supabase 접속 검증과 로컬 검증을 구분해 보고한다.
- updated_at에 의존하는 새 증분 API나 Realtime 채널 없이 기존 폴링으로 전체 흐름을 검증한다. outbox 상태 변경의 updated_at도 확인한다.

## 인수 기준

- [ ] B 압축→자동 요청→도움 필요→RAG 추천→상담→신청 요청→연계 상태→종결을 실제 DB로 검증한다.
- [ ] 앱을 열지 않아도30초 뒤 이관, 늦은 답 보존, SOS 사유 유지, 철회 후 Push 미시도를 검증한다.
- [ ] 서버 재시작 뒤 기록 유지·overdue 처리·outbox 재개·재생 중지를 검증한다.
- [ ] 초기화 세 번 반복·비시연 대상자 및 실측 프로필 보존·404 히트맵을 검증한다.
- [ ] 실제 장비/공개 원본/휴대폰·VAPID/배포 권한이 없으면 각 검증 공백을 분리해 보고한다.

## 확인 명령

작업 디렉터리는 server/다. 실제 PostgreSQL TEST_DATABASE_URL을 사용하고 테스트 스키마를 분리한다.

```bash
python -m pytest tests/test_replay.py tests/test_demo.py tests/test_consent.py tests/test_notifications.py tests/test_flow.py -q
python -m compileall -q app
```

테스트가 실패하면 구현을 수정한다. DB나 선행 모듈이 없으면 통과라고 쓰지 않는다. 실제 출력·실행하지 못한 검증을 보고한다. DB/환경이 없을 때는 준비 가능한 테스트와 구현을 남기되 통합 완료는 주장하지 않는다.

## 제외 범위

실제 보호자·기관·119 연락, 원본 없는 공개 자료 조작, 프론트 재작성, 승인 없는 운영 배포.

## 전달할 프롬프트

[DeepSeek용 B07](../../prompts/backend/B07-demo-notifications-integration.md). 파일 전체를 별도 세션에 전달한다. 보낸 뒤에는 원문을 수정하지 않고 수정 프롬프트를 새 파일로 기록한다.
