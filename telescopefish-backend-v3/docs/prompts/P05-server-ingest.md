# P05. 서버 2단계: 슬리퍼 묶음 받기

## 1. 너의 역할과 이번 작업

너는 센서 자료를 실시간으로 받는 서버를 만들어 본 백엔드 개발자다. 슬리퍼 한 짝이 1초마다 보내는 묶음을 받아 저장하고, 걸음 기록과 1분 통계로 바꾸고, 최근 값을 화면과 판정 코드에 내준다.

와이파이가 끊겼다 붙으면 묶음이 **늦게, 겹쳐서, 빠진 채로** 온다. 이때 걸음이 두 번 세어지거나 지난 일로 보호자에게 연락이 가면 안 된다. 이 부분이 이번 작업의 핵심이다.

## 2. 먼저 읽을 파일

1. `docs/tasks/README.md`의 "서버 공통 약속"
2. `docs/api-db-spec.md`의 "보행 입력 API", `GET /elders/{id}/live`의 응답 형식, "기기·보행" 테이블
3. `docs/gait-signals.md` 3장: 원시 값을 왜 그대로 남겨야 하는지
4. `docs/prompts/P02-firmware-send.md`, `docs/prompts/P03-firmware-events.md`: 보드가 실제로 무엇을 언제 보내는지
5. `server/app/core/**`, `server/tests/conftest.py`

저장소 루트의 PDF와 HWP 파일은 열지 않는다.

## 3. 수정할 수 있는 파일

`server/app/ingest/**`, `server/tests/test_ingest.py`, `server/tools/send_fake_batches.py`. 이 밖을 고쳐야 하면 멈추고 알린다.

## 4. 구현 조건

### 4-1. `POST /ingest/batch`

다음 순서로 처리한다. 순서를 바꾸지 않는다.

1. 본문 검증. `hz`는 50, `side`는 `L`/`R`, `samples`는 1~60행이고 행마다 값 9개, `t`는 0~1999이며 줄어들지 않음, `events[].type`은 3종 중 하나. 틀리면 400.
2. `X-Device-Key`를 SHA-256으로 바꿔 `devices.key_hash`와 `hmac.compare_digest`로 비교. 기기가 없거나 틀리면 401. 어느 쪽인지 알려 주지 않는다. 본문의 `side`가 등록된 발과 다르면 400.
3. `gait` 동의가 없으면 **아무것도 저장하지 않고** `200 {"stored": false, "reason": "consent_withdrawn"}`. 메모리의 최근 값도 비운다.
4. `INSERT ... ON CONFLICT (device_id, boot, seq) DO NOTHING`. 이미 있으면 `200 {"stored": true, "seq", "duplicate": true, "server_ms"}`만 돌려주고 끝낸다.
5. `devices`의 `last_seen_at`(서버 시각), `last_boot`, `last_seq`, `last_rssi`, `fw`를 고친다.
6. `process_batch(conn, elder_id, side, batch, "slipper")`.
7. 커밋한 **뒤에** 신호를 확인한다(4-5). 신호 처리에서 예외가 나도 저장은 남고 응답은 200이다.

`server_ms`는 서버의 epoch 밀리초다.

### 4-2. 시각 맞추기

- `clock`이 `ntp`면 `t0_ms`를 그대로 쓴다. 서버 시각보다 10초 넘게 앞서면 잘못된 시계로 보고 `uptime`처럼 다룬다.
- `uptime`이면 `(device_id, boot)`마다 차이 `수신 시각 − (t0_ms + 마지막 행의 t)`를 구해 **가장 작은 값**을 쓴다. 늦게 온 묶음은 차이가 크게 나오므로, 매번 새로 계산하면 걸음 간격이 흔들린다. 차이가 더 작은 묶음이 오면 그때부터 바꾼다.
- `minute.start_ms`에도 같은 차이를 더하고 분 단위로 내린다.

### 4-3. `process_batch(conn, elder_id, side, batch, source)`

재생 작업도 이 함수를 쓴다. `gait_batches`와 `devices`는 건드리지 않는다. `batch`는 본문과 같은 dict이고 시각은 이미 epoch로 맞춰져 있다고 본다.

걸음 만들기. 상태는 `(elder_id, side, source)`마다 메모리에 둔다.

- `heel_strike`: 열린 걸음이 있으면 버리고(발 떼기를 못 받은 것) 새 걸음을 연다.
- `ball_load`: 열린 걸음에 처음 한 번만 적는다.
- `toe_off`: 열린 걸음을 닫아 `step_cycles`에 한 줄 넣는다. 열린 걸음이 없는데 오면 발볼부터 디딘 것이다. 줄을 만들지 않고, **직전 뒤꿈치 시각도 지운다**. 그러지 않으면 다음 `stride_ms`가 두 걸음 길이가 된다.
- `stance_ms` = 발 뗌 − 뒤꿈치 닿음. `heel_to_ball_ms` = 발볼 − 뒤꿈치, 발볼이 없으면 `null`.
- `stride_ms` = 이번 뒤꿈치 − 같은 발의 직전 뒤꿈치. 직전이 없거나 400~3000ms를 벗어나면 `null`이다. 멈췄다 다시 걸은 간격을 걸음 간격으로 쓰지 않는다.
- `stance_ms`가 100ms보다 짧거나 3000ms보다 길면 줄을 넣지 않는다. 서 있던 시간이다.
- `peak_heel`, `peak_ball`은 그 걸음 동안 받은 원시 값의 최댓값이다.
- 새 묶음의 시각이 직전 묶음의 끝과 200ms 넘게 떨어져 있으면 열린 걸음과 직전 뒤꿈치를 지운다. 빠진 구간을 이어 붙이지 않는다.
- 시각이 이미 처리한 것보다 앞선 묶음(순서가 뒤바뀐 재전송)은 걸음을 만들지 않고 1분 통계만 넣는다.

1분 통계는 `minute`가 있을 때만 넣는다. 같은 키가 이미 있으면 새 값으로 바꾼다. 더하지 않는다. 보드가 보낸 `steps`만 걸음 수로 쓴다. 서버가 이벤트 개수로 다시 세지 않는다.

### 4-4. 최근 값

- `(elder_id, source, side)`마다 최근 60초의 행을 메모리에 둔다. 행은 `(epoch_ms, ax, ay, az, gx, gy, gz, fsr_heel, fsr_ball)`이다. 시각순을 지키고 같은 시각은 한 번만 둔다.
- 센서를 못 읽은 행의 `null`은 `None`으로 둔다. **0으로 바꾸지 않는다.**
- 여러 스레드가 함께 쓰므로 `threading.Lock`으로 보호하고, 돌려줄 때는 복사본을 준다.
- `recent_raw(elder_id, source, seconds)` → `{"L": [행...], "R": [...]}`. 행은 이름이 있는 dict로 준다: `t_ms, ax, ay, az, gx, gy, gz, heel, ball`.
- `recent_fsr(elder_id, source, seconds)` → `{"L": {"heel": [], "ball": []} 또는 None, "R": ...}`. 최근 3초 안에 받은 값이 없는 발은 `None`이다.
- 기준 시각은 서버의 현재 시각이다. 마지막으로 받은 묶음을 기준으로 하면 끊긴 뒤에도 옛 값이 실시간처럼 보인다.

### 4-5. 신호

중복이 아니고, 묶음의 마지막 시각이 지금보다 10초 넘게 늦지 않은 묶음에서만 확인한다.

1. `alert.type`이 `no_motion`이면 `cases.service.ensure_case(conn, elder_id, "edge_alert", event_key=f"no_motion:{device_id}:{boot}:{seq}", text="오래 움직임이 없음")`
2. `analysis.service.check_posture(conn, elder_id, "slipper")`가 dict를 돌려주면 `ensure_case(conn, elder_id, "posture", event_key=r["event_key"], text=r["text"])`

두 함수는 다른 세션이 만들고 있다. 지금은 빈 함수이므로 시험에서는 가짜로 바꿔 부른 횟수와 인자를 확인한다.

### 4-6. `GET /elders/{id}/live` (`worker`, `admin`)

- 명세의 형식대로 `{hz, window_s: 10, received_at, L, R, deviation}`을 준다. `check_elder()`를 거친다. 이 경로는 1초마다 불리므로 접근 기록은 같은 사용자와 대상자에 대해 1분에 한 번만 남긴다. 나머지는 `check_elder(..., log=False)`로 부른다.
- 그래프용으로 25Hz로 줄이고 `hz`에 실제 값을 적는다. 줄일 때 두 값 중 큰 쪽을 남겨 봉우리가 사라지지 않게 한다.
- 최근에 받은 출처를 쓰고 응답에 `source`를 붙인다.
- `deviation`은 `analysis.service.live_deviation(conn, elder_id, source)`의 값을 그대로 넣는다.

### 4-7. 주기 작업 (`jobs.py`)

10분마다 받은 지 6시간이 지난 `gait_batches`를 지운다.

### 4-8. 시험용 전송 도구 `server/tools/send_fake_batches.py`

슬리퍼가 없을 때 서버 전체를 시험하는 도구다. 표준 라이브러리와 `httpx`만 쓴다.

```bash
python tools/send_fake_batches.py --url http://localhost:8000/api/v1 --device SL01 --sides LR --mode walk --seconds 60
python tools/send_fake_batches.py ... --script "walk:20,slow:20,tilt:8"
python tools/send_fake_batches.py ... --csv 기록.csv --sides L
```

- 키는 환경변수 `DEVICE_KEYS`에서 읽는다. 명령줄 인자로 받지 않는다.
- 동작은 네 가지다. `walk`(한 발 간격 1.1초, 접지 0.65초), `slow`(1.7초, 1.1초), `stand`(하중 유지), `tilt`(1초 서 있다가 발이 60° 기울고 하중이 0이 된 채 멈춤). 걸음마다 3% 정도 흔들림을 주고 `--seed`로 같은 결과를 다시 만든다.
- 원시 가속도는 4096 LSB/g, 자이로는 65.5 LSB/(°/s) 정수다. 서 있을 때 가속도 크기는 약 4096이다.
- 이벤트와 1분 통계도 P03의 규칙대로 만들어 붙인다.
- `--csv`는 P01 펌웨어가 시리얼로 낸 CSV(`t_ms`부터 시작하는 열. 정확한 열 이름은 `docs/prompts/P01-firmware-sensor.md` 6-6을 본다)를 실제 시간 간격으로 다시 보낸다. 이벤트는 뒤꿈치·발볼 800/400 기준으로 만든다. 빈 IMU 칸은 `null`로 보낸다.
- 파일 첫머리에 `walk`, `slow`, `stand`, `tilt`는 **합성 신호이며 실측이 아니다**라고 적는다.

## 5. 시험 (`tests/test_ingest.py`)

1. 같은 묶음을 두 번 보내면 걸음과 1분 통계가 한 번만 들어가고 두 번째는 `duplicate: true`
2. 걸음 하나가 묶음 두 개에 걸쳐도 `step_cycles`가 정확히 한 줄이고 `stance_ms`가 맞음
3. 묶음 하나가 빠지면 그 자리의 `stride_ms`가 `null`
4. 발볼부터 디딘 걸음 뒤의 `stride_ms`가 두 배로 나오지 않음
5. 동의를 철회하면 어떤 테이블에도 줄이 늘지 않고, `/live`가 비어 있음
6. 틀린 키와 없는 기기는 같은 401
7. `uptime` 묶음에서 하나가 4초 늦게 와도 앞뒤 `stride_ms`가 그대로임
8. 15초 늦게 온 `no_motion`은 저장하되 `ensure_case`를 부르지 않음
9. `ensure_case`가 예외를 내도 응답이 200이고 묶음이 저장돼 있음
10. IMU가 `null`인 행이 `recent_raw()`에서 `None`으로 나옴
11. 한쪽 발만 보내면 `/live`의 다른 쪽이 `null`. 3초 넘게 안 보내면 둘 다 `null`

실행: `cd server && python -m pytest -q`. 그다음 서버를 켜고 전송 도구로 `walk`를 30초 보내 `/live`와 `step_cycles` 줄 수를 확인한 결과를 붙인다.

## 6. 하지 말 것

- 일별 지표, 점수, 자세 판정, 케이스 만들기, 재생 API를 만들지 않는다.
- 새 패키지를 넣지 않는다. 커밋하지 않는다. 하위 에이전트를 띄우지 않는다.
- 같은 오류를 두 번 고쳐도 안 되면 멈추고 알린다.

## 7. 끝나면 보고할 것

시험의 실제 출력, 바꾼 파일, 명세와 다르게 한 것과 이유, 실제 슬리퍼로만 확인할 수 있어 남은 것.
