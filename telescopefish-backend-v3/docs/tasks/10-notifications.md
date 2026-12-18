# 10. 알림

- **목표**: 앱 안 알림을 저장하고 휴대폰 푸시를 보낸다.
- **먼저 끝나야 할 작업**: 00, 08
- **사람이 준비할 것**: VAPID 키 한 쌍을 만들어 로컬 `.env`의 `VAPID_PUBLIC_KEY`, `VAPID_PRIVATE_KEY`에 넣는다.
- **모델**: DeepSeek V4.1 Flash 1214
- **읽을 문서**
  - `docs/tasks/README.md`의 "서버 공통 약속"
  - `docs/features/01-common.md`의 A4, A5
  - `docs/api-db-spec.md`의 "경로 목록"과 "기능 명세에 맞춰 추가한 API"의 `/notifications`·`/push/*`, `notifications`·`push_subscriptions` 테이블
- **수정 가능**: `server/app/notifications/**`, `server/tests/test_notifications.py`

## 만들 것

1. `notify()`: `notifications`에 저장하고 푸시를 보낸다. 푸시는 응답을 기다리게 하지 않고, 실패해도 저장한 알림과 케이스 처리는 그대로 둔다.
2. `GET /notifications`, `POST /notifications/read`.
3. `GET /push/vapid-public-key`, `POST /push/subscribe`, `DELETE /push/subscribe`.
4. 404나 410을 받은 구독은 지운다.
5. 받는 사람이 보호자면 보내기 직전에 `guardian_alert` 동의를 확인한다.

푸시 내용에는 제목, 문구, 열 주소만 넣는다. VAPID 키가 없으면 앱 안 알림만 동작하고 서버는 정상으로 켜진다.

## 하지 않을 것

서비스 워커와 '알림 받기' 버튼(12에서 만듦), 알림 문구 만들기(부르는 쪽에서 정함).

## 확인

```bash
cd server && python -m pytest tests/test_notifications.py -q
```

테스트는 가짜 전송으로 한다.

- [ ] 다른 사람의 알림은 조회도 읽음 처리도 되지 않는다.
- [ ] 푸시가 실패해도 앱 안 알림이 남는다.
- [ ] 동의를 철회한 보호자에게는 저장도 전송도 하지 않는다.
- [ ] 같은 기기가 다시 구독하면 행이 늘지 않고 사용자만 바뀐다.
- [ ] 어떤 응답에도 VAPID 개인키가 없다.
