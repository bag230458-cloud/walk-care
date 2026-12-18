# 02. 보행 수신

- **목표**: 슬리퍼 묶음을 받아 저장하고 걸음과 분 통계로 바꾼다. 실시간 그래프 값을 준다.
- **먼저 끝나야 할 작업**: 00
- **모델**: DeepSeek V4.1 Flash 1214
- **읽을 문서**
  - `docs/tasks/README.md`의 "서버 공통 약속"
  - `docs/api-db-spec.md`의 "보행 입력 API"(스마트폰 측정은 빠졌으니 무시), "화면이 쓰는 나머지 응답 형식"의 `/live`, "기기·보행" 테이블
  - `docs/features/03-worker-detail.md`의 C5
- **수정 가능**: `server/app/ingest/**`, `server/tests/test_ingest.py`, `server/tools/send_fake_batches.py`

## 만들 것

1. `POST /ingest/batch`: 기기 키 확인 → 동의 확인 → 중복 확인 → `gait_batches` 저장 → `devices` 상태 갱신 → `process_batch()`.
2. `process_batch()`: 이벤트를 `step_cycles`로, 1분 통계를 `minute_stats`로 바꾼다. 묶음 경계에 걸친 걸음도 이어야 한다. `minute`이 빠진 묶음이 있어도 멈추지 않는다.
3. 최근 60초의 좌우 압력 값을 메모리에 둔다. 출처별로 나눈다. `recent_fsr()`와 `GET /elders/{id}/live`가 이 값을 쓴다. 원시 가속도와 자이로도 함께 두고 `recent_raw()`로 준다. 센서를 못 읽은 행의 `null`을 0으로 바꾸지 않는다.
4. `alert`가 `no_motion`이면 `cases.service.ensure_case(..., "edge_alert")`를 부른다. 묶음을 저장한 뒤 `analysis.service.check_posture()`를 부르고, 자세 이상이면 `ensure_case(..., "posture")`를 부른다. 측정한 지 10초가 넘어 도착한 재전송 묶음으로는 신호를 만들지 않는다.
5. 주기 작업: 6시간이 지난 `gait_batches` 삭제.
6. `server/tools/send_fake_batches.py`: 슬리퍼 없이 좌우 걷기 묶음을 1초마다 보내는 시험 도구. 느린 걷기와 발을 들어 기울인 동작도 고를 수 있게 한다.

`process_batch()`는 `gait_batches`에 쓰지 않는다. 재생 자료도 이 함수를 쓰는데 실제 기기가 없기 때문이다.

## 하지 않을 것

일별 지표, 점수, 재생 API.

## 확인

```bash
cd server && python -m pytest tests/test_ingest.py -q
```

- [ ] 같은 `(device_id, boot, seq)`를 두 번 보내면 한 번만 저장되고 두 번째는 `duplicate: true`다.
- [ ] 동의를 철회한 대상자는 아무것도 저장되지 않고 `{"stored": false, "reason": "consent_withdrawn"}`이 온다.
- [ ] 틀린 기기 키는 401이다.
- [ ] `clock: "uptime"`인 묶음은 받은 시각으로 맞춘다.
- [ ] 한쪽 발만 들어오면 `/live`의 다른 쪽이 `null`이다.
