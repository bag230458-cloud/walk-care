# 09. 상담, 연계, 종결

- **목표**: 상담 기록을 저장하고, 제안한 서비스의 결과를 갱신하고, 케이스를 종결한다.
- **먼저 끝나야 할 작업**: 00, 08
- **모델**: DeepSeek V4.1 Flash 1214
- **읽을 문서**
  - `docs/tasks/README.md`의 "서버 공통 약속"
  - `docs/features/06-worker-consult.md`, `docs/features/04-worker-cases.md`의 D4
  - `docs/api-db-spec.md`의 "상담 기록 저장", "기능 명세에 맞춰 추가한 API"의 `/service-links/{id}`·`PATCH /cases/{id}`·`GET /cases`, "판정·케이스" 테이블
- **수정 가능**: `server/app/consults/**`, `server/app/cases/**`(종결과 `next_date`·`next_action`만), `server/tests/test_consults.py`

## 만들 것

1. `GET /cases/{id}/consults`, `POST /cases/{id}/consults`. 상담과 연계 항목을 한 번에 저장하고, 하나라도 실패하면 모두 되돌린다.
2. `PATCH /service-links/{id}`: F3 표에 있는 전환만 허용한다.
3. `PATCH /cases/{id}` `{status: "closed", outcome}`.
4. `GET /cases`의 `next_date`, `next_action`: 가장 최근 상담 기준.

케이스 상태는 08에서 만든 함수로만 바꾼다.

## 하지 않을 것

재학습, 실제 기관 신청, 화면.

## 확인

```bash
cd server && python -m pytest tests/test_consults.py tests/test_cases.py -q
```

- [ ] `false_alarm`과 `no_need`는 `closed`로, `link`와 `monitor`는 `consulting`으로 바뀐다.
- [ ] 상담 내용이 비었거나 `next_date`가 지난 날짜면 400이다.
- [ ] 표에 없는 전환과 종결한 케이스의 연계 변경은 409다.
- [ ] 종결한 뒤에도 안부, 상담, 연계 이력을 읽을 수 있다.
- [ ] 종결한 사람에게 새 변화가 생기면 새 케이스가 만들어진다.
