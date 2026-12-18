# P16. 서버: 상담 저장, 연계, 종결, 어르신의 보고, 보호자의 신청 요청

## 1. 너의 역할과 이번 작업

너는 기록이 사라지거나 두 번 저장되지 않게 만드는 백엔드 개발자다. 이 작업이 끝나면 시연 흐름의 마지막(추천 → **상담 기록 → 연계 → 종결**)이 서버에 저장된다. 여기에 계획서 비교 뒤 더한 어르신의 상태 알리기, 긴급 도움 요청, 보호자의 신청 요청을 함께 만든다.

시간이 모자라면 4장(상담·연계·종결)을 먼저 끝내고 보고한 뒤 5장으로 간다.

## 2. 먼저 읽을 파일

1. `docs/features/06-worker-consult.md`의 F1~F3, `docs/features/04-worker-cases.md`의 D4
2. `docs/features/09-elder-app.md`의 I6·I7, `docs/features/08-guardian-app.md`의 H7
3. `docs/api-db-spec.md`의 "상담 기록 저장", "기능 명세에 맞춰 추가한 API", "계획서 비교 뒤 추가한 API", "판정·케이스" 테이블
4. `docs/tasks/README.md`의 "서버 공통 약속", `server/app/core/**`, `server/app/cases/**`, `server/app/elders/**`, `server/migrations/001_init.sql`

저장소 루트의 PDF와 HWP 파일은 열지 않는다.

## 3. 수정할 수 있는 파일

- `server/app/consults/**`(새로), `server/tests/test_consults.py`(새로)
- `server/app/cases/**`: `PATCH /cases/{id}`의 종결 부분, `sos` 전환, `service_links`의 `requested_at`
- `server/app/elders/**`: `last_report`와 `sos` 필드를 더하는 부분만
- `server/app/main.py`: 라우터 등록 한 줄
- `elder_reports` 테이블이나 `service_links.requested_at`이 `001_init.sql`에 없으면 `server/migrations/002_reports.sql`

## 4. 상담, 연계, 종결

### 4-1. `POST /cases/{id}/consults` (`worker`)

- 본문은 명세의 형식. `summary`는 앞뒤 빈칸을 자르고 비면 400. `decision`은 네 가지. `next_date`는 KST 오늘보다 앞이면 400. 종결한 케이스면 409.
- `services`의 각 항목은 `source`와 `service_id` 또는 `place_id` 중 하나가 있어야 한다. **화면이 보낸 이름을 그대로 믿지 않는다.** 공공데이터 캐시(`welfare_services`, `places`)에서 찾아 그 이름을 쓰고, 없으면 400이다.
- 트랜잭션 하나에서 케이스 줄을 `FOR UPDATE`로 잡고: 상담 저장 → 같은 케이스에 이미 있는 서비스·시설은 빼고 `service_links`를 `proposed`로 저장 → 상태 전환(`link`·`monitor`는 `consulting`, `false_alarm`·`no_need`는 `closed`와 `closed_at`, `outcome: null`).
- 종결로 끝나면 기다리던 안부 요청을 `cancelled`로 닫는다.
- 응답은 `201`과 저장한 상담(`services` 포함), 만든 연계 목록이다.
- `GET /cases/{id}/consults`는 최신순.

### 4-2. `PATCH /service-links/{id}` (`worker`)

F3 표의 전환만 된다. 나머지는 409. 종결한 케이스면 409. 내 담당이 아니면 403. `requested_at`은 바꾸지 않는다.

### 4-3. `PATCH /cases/{id}` 의 종결

`{status: "closed", outcome}`. `outcome`은 `linked`, `stable`, `declined`. `consulting`일 때만 되고 아니면 409. 기다리던 안부 요청은 `cancelled`. `facts`나 `need_type`과 함께 보내면 400.

## 5. 어르신의 보고와 보호자의 신청 요청

### 5-1. `POST /me/reports` (`elder`)

- `kind`는 일곱 가지. 나머지는 400. `gait` 동의를 철회했어도 받는다(걸음 자료가 아니다).
- `sos`가 아니면 `elder_reports`에 넣고 끝이다. 케이스, 점수, 알림을 건드리지 않는다.
- `sos`: 대상자별 `pg_advisory_xact_lock` 안에서
  1. 60초 안의 `sos`가 있으면 새로 만들지 않고 그것을 `200`으로 돌려준다.
  2. 열린 케이스가 없으면 `trigger: "sos"`로 만들고 바로 `escalated`. 있으면 `reasons`에 더하고, `consulting`이 아니면 `escalated`, `escalate_reason: "sos"`로 바꾼다.
  3. 기다리던 안부 요청은 그대로 둔다. 나중에 마감돼도 `escalate_reason`을 덮어쓰지 않는다.
  4. 담당 복지사와, 알림에 동의한 보호자에게 `notifications.service.notify`를 부른다. 문구에는 위치와 의료 정보를 넣지 않는다.
- **전화, 문자, 이메일, 119 연락 코드를 넣지 않는다.**

### 5-2. 조회에 더하는 필드

`last_report`(오늘 KST 것만, `sos` 포함 가장 최근 것)와 `sos: {created_at, seen} | null`(가장 최근 것. 날이 바뀌어도 확인 전이면 남아 있어야 한다)을 명세가 정한 응답에 더한다. `seen`은 그 보고의 `case_id`가 가리키는 케이스가 `consulting`이나 `closed`일 때 참이다. `GET /elders`는 `seen: false`인 사람을 맨 앞에 둔다. 사람마다 쿼리를 따로 보내지 말고 한 번에 읽는다.

### 5-3. `GET /me/services`, `POST /me/services/{link_id}/request` (`guardian`)

- 나와 연결되고 `guardian_alert` 동의가 있는 어르신의, 가장 최근 케이스에 있는 `service_links`만. 상담 내용(`summary`), 결정, 점수, 복지사의 메모는 넣지 않는다.
- 요청은 `status = 'proposed' AND requested_at IS NULL`인 줄을 한 번의 `UPDATE ... RETURNING`으로 바꾼다. 바뀐 줄이 없으면 404, 403, 409를 구분해 답한다.
- 실제 기관에 신청하지 않는다.

## 6. 시험 (`tests/test_consults.py`)

1. 상담 저장 → `consulting`, 연계 2개 `proposed`. 다시 로그인해 읽어도 같음
2. 같은 서비스로 한 번 더 저장 → 상담은 2개, 연계는 2개 그대로
3. 내용이 빈칸, 어제 날짜, 캐시에 없는 `service_id` → 400이고 아무것도 저장되지 않음
4. `false_alarm` → `closed`, `outcome`은 `null`, 기다리던 요청은 `cancelled`
5. F3 표의 전환 전부와 표에 없는 전환 전부
6. `escalated`에서 종결 → 409, `consulting`에서 종결 → 200, 그 뒤 상담 저장 → 409
7. 다른 복지사의 케이스 → 403
8. 보고 6종 → 케이스 수, 점수, 알림 수가 그대로
9. `sos`: 케이스 없음 → 새 `escalated`, 안부 요청 0개. `checking` → `escalated`, 마감 뒤에도 이유는 `sos`. `consulting` → 상태 그대로, 이유만 추가
10. `sos`를 스레드 10개가 동시에 → 보고 1개, 열린 케이스 1개
11. 보호자 응답 JSON에 `summary`(상담 내용), `score`, `steps`, `decision` 키가 없음. 서비스 설명의 `summary`는 공공데이터 문장과 같음
12. 신청 요청 두 번 → 두 번째는 409. `guardian2`가 요청 → 403

실행: `cd server && python -m pytest -q`

## 7. 하지 말 것

새 패키지를 넣지 않는다. 커밋하지 않는다. 하위 에이전트를 띄우지 않는다. 같은 오류를 두 번 고쳐도 안 되면 멈추고 알린다. 시험이 실패하면 기대값이 아니라 구현을 고친다.

## 8. 끝나면 보고할 것

시험의 실제 출력, 바꾼 파일, 명세와 다르게 한 것과 이유, 확인하지 못한 것.
