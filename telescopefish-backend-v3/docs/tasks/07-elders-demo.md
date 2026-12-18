# 07. 대상자, 지도, 시연 관리

- **목표**: 대상자 조회와 동의, 동별 집계, 어르신 첫 화면, 시연 초기화 API를 만든다.
- **먼저 끝나야 할 작업**: 00, 02, 03, 08
- **사람이 준비할 것**: `README`의 "시작 전에 사람이 정할 것" 중 시연 대상자 기록의 출처. 중구 15개 동의 중심 좌표.
- **모델**: DeepSeek V4.1 Flash 1214
- **읽을 문서**
  - `docs/tasks/README.md`의 "서버 공통 약속"
  - `docs/api-db-spec.md`의 "GET /elders 응답", "화면이 쓰는 나머지 응답 형식"의 `/elders/{id}`·`/map/risk`·`/me/today`·`/me/elders`, "기능 명세에 맞춰 추가한 API"의 `/elders`·`/map/risk`·`/consent`
  - `docs/features/02-worker-elders.md`(B1, B2), `07-worker-map.md`(G1), `08-guardian-app.md`(H5), `09-elder-app.md`, `10-admin-demo.md`(J1, J2, J5)
  - `web/src/api/mock.ts` (어르신 A~H의 예시 자료)
- **수정 가능**: `server/app/elders/**`, `server/app/demo/**`, `server/tests/test_elders.py`, `server/tests/test_demo.py`, `data/demo/**`

## 만들 것

1. `GET /elders`, `GET /elders/{id}`, `GET /map/risk`, `GET /me/today`, `GET /me/elders`.
2. `PUT /elders/{id}/consent`: 변경 이력을 남긴다. 보호자 알림을 철회하면 `cancel_pending_checkins()`를 부른다.
3. `POST /demo/scenario/{name}`: 시연 대상자의 기록만 지우고 어르신 A~H를 다시 넣은 뒤 `recompute()`로 점수를 계산한다. 점수를 직접 써 넣지 않는다. 가상 값에는 모두 `source: "virtual"`을 붙인다.
4. `POST /demo/timeline/start`, `GET /demo/timeline`: J5. 값과 순서는 `docs/gait-signals.md` 5장.

시연 자료가 만족해야 할 것:

| 대상자 | 상태 |
| --- | --- |
| 팀장 (슬리퍼를 신는 사람) | 실측 전용. 가상 이력을 넣지 않는다. 보호자 있음 |
| 어르신 A | 급락. 노인맞춤돌봄서비스를 이용 중. 보호자 있음. 이용 여부를 모르는 B와 추천이 다름 |
| 어르신 B | 가상 28일만 있는 상태로 시작. J5로 이틀을 열면 급락이 확정됨. 보호자 있음. 하루 압축 시연의 주인공. 날씨 점수 없이도 80점이 넘지만 보호자에게 먼저 요청 |
| 보호자 없는 어르신 1명 | 이유와 함께 바로 `escalated` |
| 어르신 D | 걸음새는 그대로인데 외출만 줄어듦. A와 추천이 다름 |
| 나머지 | 평소와 같음, 기준선 형성 중, 수신 끊김이 한 명 이상씩 |

## 하지 않을 것

재생 API, 관리자 화면, 대상자 등록·수정.

## 확인

```bash
cd server && python -m pytest tests/test_elders.py tests/test_demo.py -q
```

- [ ] 담당이 아닌 대상자는 목록에 없고, 직접 열면 403이다.
- [ ] 대상자 상세를 열면 `access_logs`에 남는다.
- [ ] 마지막 수신 후 10분이 지나면 `stale`이고 발굴 후보 수에서 빠진다.
- [ ] `/me/elders`는 보호자와 연결된 어르신만 주고, 응답에 걸음 수와 점수가 없다.
- [ ] 동별 합계가 전체 대상자 수와 같다.
- [ ] 초기화를 두 번 연달아 해도 결과가 같고, 시연용이 아닌 대상자는 그대로다.
- [ ] 위 표의 상태가 `recompute()` 결과로 나온다.
