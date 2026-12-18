# ARDUINO_INTEGRATION — 스마트 슬리퍼 하드웨어 연동 명세

작성 기준: 2026-12-18, 2F 사전 연동 단계. 실제 배선·GPIO 핀·ADC 감쇠 설정은 하드웨어 담당자가 확정하며 이 문서는 핀을 임의로 지정하지 않는다. 인증키·비밀번호 실값은 문서·로그·저장소에 쓰지 않는다.

## 1. 확정 하드웨어 구성

- 한 발(한쪽): ESP32-C3 Super Mini 1개, MPU-6050 1개, FSR402 2개(뒤꿈치 1, 엄지쪽 발볼 1), 170홀 미니 브레드보드 1개
- 전체: ESP32-C3 2개(왼발·오른발), MPU-6050 2개, FSR402 4개. 좌우 보드는 각각 독립적으로 부팅하고 Wi-Fi로 같은 Python 서버에 전송한다.
- 서버는 추가 GPIO·핀을 알 필요가 없다. 각 보드는 자기 `side`(`left`/`right`)의 1초 v1 패킷을 전송하고, 서버가 좌우를 같은 세션·같은 시간축으로 짝지어 12채널 IMU와 4채널 압력을 구성한다.
- ESP32-C3의 FSR402 입력은 **ADC1 채널** 사용을 전제로 한다. GPIO 핀 번호, ADC 감쇠(attenuation), 분압 회로, FSR402 장착 방향은 하드웨어 담당자가 정한다.

## 2. 서버 실행 및 접속 주소

```bash
cd /Users/<user>/Lee/대외활동/Farming
WALKCARE_DEVICE_TOKEN='<DEVICE_TOKEN>' .venv/bin/python -m app.server \
  --host 0.0.0.0 --port 8000 --db data/presentation.db
```

- `WALKCARE_DEVICE_TOKEN`은 서버와 아두이노 펌웨어에만 같은 값으로 설정한다. 문서·채팅·소스에 실값을 쓰지 않는다.
- 서버 PC의 같은 Wi-Fi/LAN IP 확인 예: macOS `ipconfig getifaddr en0`, Linux `hostname -I`. 포트는 `--port`로 정한 값(기본 8000).
- 아두이노에서 접근할 기본 주소: `http://<SERVER_IP>:<PORT>`.
- 접속 확인: `curl http://<SERVER_IP>:<PORT>/api/health` → `{"ok":true,...}`.
- 서버 PC 방화벽에서 해당 포트의 로컬 네트워크 인바운드 허용이 필요할 수 있다. 서버는 `127.0.0.1`만 바인딩하면 외부 기기에서 접속할 수 없으므로 `--host 0.0.0.0` 사용 여부를 확인한다.

## 3. 장치 인증과 API 주소

센서 API는 모두 `X-Device-Token: <DEVICE_TOKEN>` 헤더가 필요하다. 사용자 로그인 쿠키와 별개다.

| 용도 | 메서드 | 경로 | 인증 |
|---|---|---|---|
| 세션 등록/상태 갱신 | POST | `/api/sensor/sessions` | `X-Device-Token` |
| 1초 센서 패킷 전송 | POST | `/api/sensor/packets` | `X-Device-Token` |
| 센서 보정 제출 | POST | `/api/sensor/calibrations` | `X-Device-Token` |
| 서버 상태 확인 | GET | `/api/health` | 없음 |

- Content-Type은 `application/json; charset=utf-8`을 사용한다.
- 전송 실패 시 응답 본문은 `{"error":{"code":"...","message":"...","details":...}}` 형태다. `401 device_auth_failed`이면 토큰 불일치, `503 device_token_unconfigured`이면 서버 환경변수 누락이다.
- 본문 최대 크기 1,000,000바이트, 센서 API는 일반적으로 200을 반환한다. 잘못된 JSON/필드는 400, 권한은 401/403, 없는 세션·기기는 404, 철회·세션 충돌은 409, 토큰 미설정은 503이다.

## 4. 세션 등록 요청 예시

1초 패킷을 보내기 전에 같은 `session_id`로 세션을 등록한다. 왼쪽·오른쪽은 같은 `session_id`·`device_pair_id`를 공유한다.

```http
POST /api/sensor/sessions
X-Device-Token: <DEVICE_TOKEN>
Content-Type: application/json

{
  "session_id": "ard-B-20261218-01",
  "participant_id": "B",
  "device_pair_id": "ESP32C3-PAIR-B",
  "source": "arduino_realtime",
  "wear_state": "worn",
  "measurement_active": true,
  "closed": false
}
```

- `participant_id`는 시연 참여자 ID(예: `A`, `B`, `C`), `device_pair_id`는 좌우 보드 한 쌍의 ID다. 새 세션은 `source="arduino_realtime"`으로 등록해야 실기기 보정 경로가 활성화된다.
- `wear_state`: `worn`(착용 확인), `not_worn`(미착용), `unconfirmed`(착용 미확인). 측정 시작 전 `worn`으로 등록하지 않으면 모델은 판정을 보류한다.
- 응답은 `{"ok":true,"session_id":"...","snapshot":{...}}`. `snapshot.packet_count`는 수락된 패킷 수, `snapshot.ml`·`snapshot.display`는 현재 상태다.
- 같은 `session_id`로 다시 호출하면 `participant_id/device_pair_id/source`는 변경할 수 없고 `measurement_active`, `wear_state`, `closed`만 갱신된다.

## 5. v1 패킷 형식 — 11칸 행과 12채널 모델 입력

한 패킷은 한쪽 발의 1초 창(50Hz × 1초 = 50행)을 나타낸다. **한 행은 반드시 11칸**이며, 좌우 IMU 모델 입력 12채널과 혼동하지 않는다.

```text
인덱스:  0      1      2      3     4     5      6      7      8      9      10
의미:   rel_ms  heel   ball   null  null  ax     ay     az     gx     gy     gz
```

- 인덱스 3, 4는 예약 칸이며 반드시 JSON `null`이어야 한다(현재는 사용하지 않음).
- 인덱스 0~10 외 12번째 칸을 추가하지 말 것. v1 검증에서 11칸이 아니면 400으로 거절된다.
- `side`는 행에 넣지 않고 패킷 최상위 `side`에 `left` 또는 `right`로 쓴다.
- **12채널 모델 입력**은 서버가 좌우 패킷을 합쳐 만든다: `[왼발 ax,ay,az, gx,gy,gz, 오른발 ax,ay,az, gx,gy,gz]` × 50Hz 100샘플(2초) = `(12,100)`. 따라서 11칸 행 2개(왼쪽 1행+오른쪽 1행)가 아니라, 각 발의 패킷을 같은 1초 창에 50행씩 보내야 양발 2초 윈도우가 완성된다.
- 왼쪽 패킷의 `heel/ball`은 왼발 뒤꿈치/발볼, 오른쪽 패킷의 `heel/ball`은 오른발 뒤꿈치/발볼이다. 총 4개 압력 채널이 된다.

### 5.1 50Hz·1초 패킷 예시(왼발)

```json
{
  "format_version": "v1",
  "session_id": "ard-B-20261218-01",
  "device_pair_id": "ESP32C3-PAIR-B",
  "side": "left",
  "device_id": "esp32c3-left-01",
  "boot_id": "left-boot-20261218-a",
  "seq": 0,
  "t0_ms": 1797600000000,
  "imu_units": "mpu6050_lsb",
  "mpu6050_accel_range_g": 2,
  "mpu6050_gyro_range_dps": 250,
  "imu_calibrated": false,
  "pressure_mode": "adc",
  "rows": [
    [0,   2120, 1180, null, null,  -812,  120, 16320,  -22,   5,   3],
    [20,  2040, 1210, null, null,  -790,  118, 16310,  105,  10,  -8],
    [40,  1980, 2240, null, null,  -760,  104, 16290,  310,  18, -15]
  ]
}
```

- 실제 전송 시 `rows`는 `rel_ms` 0, 20, 40, …, 980의 50행이어야 한다. 위 예시는 행 구조 설명을 위해 3행만 표시했다.
- 오른발은 별도 패킷으로 `side:"right"`, 별도 `device_id`, 별도 `boot_id`, 별도 `seq`를 사용하며 같은 `t0_ms`로 보낸다.
- `t0_ms`는 밀리초 단위 Unix epoch 또는 좌우가 공유하는 동기 기준 시각(ms)이다. 같은 1초 창의 좌우 패킷은 같은 `t0_ms`를 사용한다.
- `rows`의 각 행에서 인덱스 1,2가 압력값이며 `pressure_mode`에 따라 해석이 달라진다(아래 7절).
- 원시값 0은 유효한 값이다. 누락을 0으로 채우지 말고 해당 행 자체를 보내지 않거나 `null`이 필요한 예약 칸만 null로 둔다. 행 수/100ms 구간이 빠지면 그 창은 불충분으로 처리된다.

### 5.2 센서 메타 필드(최상위, 선택이지만 실기기에서는 명시 권장)

| 필드 | 자료형 | 허용값/기본값 | 의미 |
|---|---|---|---|
| `format_version` | string | `"v1"` 필수 | 패킷 형식 |
| `session_id` | string | 필수 | 세션 ID |
| `side` | string | `"left"`/`"right"` 필수 | 이 패킷을 보낸 발 |
| `device_id` | string | 필수 | 보드 식별자(좌우 다름) |
| `boot_id` | string | 필수 | 이 보드의 부팅 1회마다 새로 만드는 값 |
| `seq` | integer ≥ 0 | 필수 | **보드·부팅별 독립** 1초 패킷 순번 |
| `t0_ms` | number ≥ 0 | 필수 | 1초 창 시작 시각(ms) |
| `device_pair_id` | string/null | 세션 값과 같아야 함 | 좌우 기기 쌍 |
| `imu_units` | string | 기본 `"common"`; `"common"`\|`"mpu6050_raw"`\|`"mpu6050_lsb"` | IMU 값의 단위/원시 형식 |
| `imu_calibrated` | boolean | 기본 `false` | 펌웨어에서 이미 보정했으면 `true` → 서버 보정 중복 적용 금지 |
| `mpu6050_accel_range_g` | integer | `imu_units="mpu6050_lsb"`일 때 필수: `2\|4\|8\|16` | MPU-6050 가속도 풀스케일 범위 |
| `mpu6050_gyro_range_dps` | integer | `imu_units="mpu6050_lsb"`일 때 필수: `250\|500\|1000\|2000` | MPU-6050 각속도 풀스케일 범위 |
| `pressure_mode` | string | 기본 `"normalized"`; `"normalized"`\|`"adc"` | 압력 칸 해석 방식 |

## 6. MPU-6050 값 변환 — `mpu6050_raw`와 `mpu6050_lsb` 구분

서버는 `imu_units`에 따라 다음처럼 변환한 뒤 모델 계약 단위(m/s², rad/s, 중력 포함)로 맞춘다.

1. **`imu_units="mpu6050_lsb"` — 실제 센서 레지스터/드라이버 정수값**
   - 행 인덱스 5~7은 MPU-6050 가속도 레지스터 원시 정수(LSB), 8~10은 자이로 원시 정수(LSB)다.
   - 범위 설정을 반드시 함께 보낸다. 서버는 임의 기본 범위를 가정하지 않으며, 범위가 없으면 패킷을 400으로 거절한다.
   - 변환: `accel_g = raw_accel / LSB_PER_G`, `gyro_dps = raw_gyro / LSB_PER_DPS`. 이후 `mpu6050_to_common()`으로 `m/s² = g × 9.80665`, `rad/s = deg/s × π/180` 변환.
   - 표준 감도(데이터시트 설정 기준): 가속도 `±2g=16384`, `±4g=8192`, `±8g=4096`, `±16g=2048 LSB/g`; 자이로 `±250=131`, `±500=65.5`, `±1000=32.8`, `±2000=16.4 LSB/(°/s)`.

2. **`imu_units="mpu6050_raw"` — 이미 g·deg/s로 환산된 실수값**
   - 예: 드라이버가 `ax_g = raw/16384.0`, `gx_dps = raw/131.0`로 변환해 준 경우. 서버는 `mpu6050_to_common()`만 적용하고 LSB 나눗셈은 하지 않는다.

3. **`imu_units="common"` — 이미 m/s²·rad/s(중력 포함)**
   - 서버는 단위 변환을 하지 않는다. 펌웨어에서 `mpu6050_to_common()`과 보정을 모두 끝낸 경우 `imu_calibrated: true`와 함께 보낸다.
   - `imu_calibrated: true`이면 서버의 `apply_imu_calibration()`을 적용하지 않는다(중복 보정 금지). 서버 보정 API로 보정할 계획이면 `false`로 보낸다.

- 변환·보정 적용 결과는 스냅샷 `processing`에 패킷 수로 표시된다: `unit_conversion_applied_packets`, `register_lsb_conversion_packets`, `imu_calibration_applied_packets`, `firmware_calibrated_packets`.
- 시뮬레이터(`sensor_simulator`)와 SIMUL 공개 재생(`simul_public_replay`)에는 실제 기기 보정값과 단위 변환을 적용하지 않는다.

## 7. FSR402 ADC 입력과 센서별 독립 보정

- 각 발의 뒤꿈치 FSR402와 엄지쪽 발볼 FSR402는 **각각 별도 ADC1 채널**로 읽는다. 한 보드에서 두 FSR을 하나의 ADC로 합치지 않는다.
- ESP32-C3 ADC1 원시값은 `pressure_mode:"adc"`와 함께 행 인덱스 1(heel), 2(ball)에 넣는다. 하드웨어 담당자 확인 기준 **FSR402 감지 범위 상한 약 2kgf, ESP32-C3 12bit ADC 출력 0~4095**다.
- ADC 값은 **0 이상 4095 이하만 유효**하다. 0과 4095 자체는 유효한 입력이며, 음수·4096 이상·비유한값은 `400 invalid_sensor_packet`으로 거절된다.
- `pressure_mode:"adc"`의 ADC 카운트는 보정 후 상대 접촉 강도(0~1)로만 사용한다. **`ADC/4095×2kg` 같은 kgf/체중 환산은 하지 않는다**(FSR402 비선형·분압 회로·장착 조건 때문). 이미 0~1로 정규화해 보낼 때는 `pressure_mode:"normalized"`(기본)를 사용하며 이 경우 ADC 범위 검증·ADC 보정을 중복 적용하지 않는다.

### 7.1 ADC 보정값

보정 API(`POST /api/sensor/calibrations`)의 같은 `side` 데이터에 센서별로 아래 값을 제출한다.

| 센서 | 무부하 ADC | 착용 ADC | 선택: 정규화 목표 |
|---|---|---|---|
| 뒤꿈치 | `adc_heel_unloaded` | `adc_heel_worn` | `pressure_heel_unloaded`, `pressure_heel_worn` |
| 발볼 | `adc_ball_unloaded` | `adc_ball_worn` | `pressure_ball_unloaded`, `pressure_ball_worn` |

- 변환식: `ratio = (raw_adc - adc_unloaded) / (adc_worn - adc_unloaded)`, `pressure = pressure_unloaded + ratio × (pressure_worn - pressure_unloaded)`, 결과는 0~1로 클리핑. 목표값을 생략하면 0/1을 사용한다.
- **무부하/착용 값이 없거나 같으면**(분모 0 포함) 해당 센서는 압력 0으로 정상 처리하지 않는다. 서버는 그 패킷을 `pressure_adc_missing_calibration_packets`로 세고 `calibration.status`를 `calibrated`로 유지하지 않으며, `quality="insufficient"`, `display.state="calibration_required"`(또는 보정 미완료 보류)로 표시한다.
- 뒤꿈치·발볼 중 하나만 보정값이 잘못되어도 해당 패킷은 보정 미완료/측정 불충분으로 간주한다. 두 센서의 보정값은 서로 대체하지 않는다.
- 실제 보정값은 실물을 들고 무부하/착용 상태에서 측정한 뒤 제출한다. 테스트용 수치는 테스트 DB에서만 사용하며 실제 완료로 안내하지 않는다.

## 8. 센서 보정 API 사용 방법

```http
POST /api/sensor/calibrations
X-Device-Token: <DEVICE_TOKEN>
Content-Type: application/json

{
  "device_pair_id": "ESP32C3-PAIR-B",
  "side": "both",
  "status": "calibrated",
  "gyro_bias_rad_s": [0.0, 0.0, 0.0],
  "accel_offset_m_s2": [0.0, 0.0, 0.0],
  "accel_scale": [1.0, 1.0, 1.0],
  "gravity_m_s2": 9.80665,
  "sample_rate_hz": 50.0,
  "axis_orientation": "left/right mounting verified by hardware team",
  "pressure_heel_unloaded": 0.0,
  "pressure_ball_unloaded": 0.0,
  "pressure_heel_worn": 1.0,
  "pressure_ball_worn": 1.0,
  "adc_heel_unloaded": 0,
  "adc_heel_worn": 0,
  "adc_ball_unloaded": 0,
  "adc_ball_worn": 0,
  "saturation_accel": false,
  "saturation_gyro": false
}
```

- 위 ADC 0 값은 형식 예시일 뿐 실제 값이 아니다. 무부하·착용 값이 0으로 같으면 보정 미완료로 처리된다.
- `side`: `left`, `right`, `both`. 좌우 센서를 각각 보정하면 `left`/`right`로 두 번 제출해도 된다. `calibrated`가 되려면 왼쪽·오른쪽 모두 유효한 보정이 있어야 한다.
- `status="calibrated"` 필수 필드: `gyro_bias_rad_s`, `accel_offset_m_s2`, `accel_scale`, `gravity_m_s2`, `sample_rate_hz`, `axis_orientation`, `pressure_heel_unloaded`, `pressure_ball_unloaded`, `pressure_heel_worn`, `pressure_ball_worn`, `saturation_accel`, `saturation_gyro`. ADC 필드는 `pressure_mode:"adc"` 사용 시 실질적으로 추가 필요하다.
- `apply_imu_calibration()` 적용: `(accel_mps2 - accel_offset_m_s2) / accel_scale`, `gyro_rad_s - gyro_bias_rad_s`. IMU 보정은 보정값 제출 후 과거 패킷까지 재평가된다.
- 응답: `{"ok":true,"device_pair_id":"...","side":"...","status":"calibrated","saved_at":"..."}`. 잘못된 형식은 400 `invalid_calibration`, 미등록 기기 쌍은 404 `device_pair_not_found`, 참여 철회는 409.
- `imu_calibrated: true`인 펌웨어 내장 보정은 서버 보정과 중복 적용되지 않는다.

## 9. 좌우 독립 부팅·순번·시간 동기화

- **독립 부팅**: 각 보드는 자기 `device_id`(예: `esp32c3-left-01`, `esp32c3-right-01`)와 부팅마다 새 `boot_id`를 사용한다. 전원이 재투입되면 `boot_id`를 바꾸고 `seq`를 0부터 다시 시작한다. 서버 중복 키는 `(session_id, side, device_id, boot_id, seq)`이므로 좌우·재부팅 간 순번이 서로 간섭하지 않는다.
- **장치별 순번**: `seq`는 같은 보드·같은 부팅 안에서 1초 패킷마다 1씩 증가한다. 좌우 `seq`는 같지 않아도 되고 각자 관리한다.
- **같은 창 시간축**: 좌우 패킷의 `t0_ms`를 같은 1초 경계(예: 1000ms 배수)에 맞춘다. 각 보드의 시간을 NTP/게이트웨이 시각 등으로 맞추고, 패킷의 `rows[i].rel_ms`는 해당 창 시작부터 0,20,…,980ms가 되게 한다. 서버는 `abs_ms = t0_ms + rel_ms`로 좌우를 결합한다.
- **품질 기준**: 서버는 각 발 최근 2초(100샘플) 창에서 양쪽 마지막 샘플 시각 차가 60ms를 넘으면 `sensor_sync_mismatch`, 500ms를 넘거나 한쪽이 부족하면 `sensor_missing`/`insufficient_window`로 모델을 보류한다. 1초 창마다 좌우 모두 100ms 10구간(10개 bin)이 채워져야 규칙 분석의 유효 창이 된다.
- **재전송**: 같은 패킷(같은 중복 키+같은 내용)을 다시 보내면 `duplicate:true`로 한 번만 집계한다. 같은 키에 다른 내용이 오면 `conflict:true`로 기존 패킷을 유지하고 품질을 불충분으로 표시한다. Wi-Fi 실패 시 같은 `boot_id`·`seq`로 재전송하면 안전하다.
- 역순 도착·늦은 패킷은 서버가 정렬·재구성해 집계한다. 다만 가능하면 시간 순서대로 보내고, 무선 지연을 줄이기 위해 1초 패킷을 만든 직후 전송한다.

## 10. 샘플링·전송 주기와 CNN-LSTM 추론

- 목표 샘플링 50Hz(20ms 간격), 패킷 1개 = 1초 = 50행. `rel_ms`는 0,20,40,…,980.
- 좌우 보드가 각각 매 1초 자기 패킷을 전송한다. 서버는 최근 2초(100샘플) 양발 IMU로 12채널 `(12,100)`을 만들고 활성 CNN-LSTM ONNX(`simul-cnn-lstm-v1.0.0`)을 CPU 추론한다. 움직이는 1초마다 새 윈도우를 평가한다.
- IMU는 50Hz 고정(모델 계약), 2초 윈도우(100샘플), 1초 이동. 계약과 다른 샘플링/윈도우는 `feature_contract_mismatch`로 보류한다.
- 모델 입력 단위는 m/s²(중력 포함), rad/s다. 4개 압력 채널(뒤꿈치/발볼 × 좌/우)은 별도로 규칙 기반 걸음·정지와 보행 특징에 사용한다.
- `snapshot.gait_features`에서 좌우 걸음 수, 접지 시간(contact_time_ms), **같은 발** 연속 접촉 간격(step_interval_ms / same_foot_contact_interval_ms), **양발 번갈아** 접촉 간격(alternating_step_interval_ms), 뒤꿈치→발볼 접촉 시점 차이(heel_to_ball_ms), 좌우 접지 시간 비대칭(contact_time_asymmetry_ms/pct), 정지 시간(stationary_seconds), 시간대별 활동량(activity_by_minute)을 확인할 수 있다. 4채널 압력이 없으면 `pressure_available:false`와 null/빈 배열로 표시된다.
- `snapshot.pressure_sensors`에서 4개 센서의 ADC 원시값·상대 접촉 강도·상한/하한 도달·포화 의심 지속 시간·비율·센서 품질·원시값 분포를 확인할 수 있다(아래 14절).

## 11. 전송 후 정상 수신 확인

1. 세션 등록 응답이 200이고 `ok:true`인지 확인한다.
2. 각 패킷 응답의 `accepted:true`(또는 의도한 재전송만 `duplicate:true`)와 `snapshot.packet_count` 증가를 확인한다.
3. `snapshot.ml_window.valid`가 2초 뒤 `true`, `snapshot.ml.prediction_status`가 `"predicted"`(보정 완료·착용 확인·연결 정상일 때)인지 확인한다.
4. `snapshot.processing.imu_calibration_applied_packets`, `pressure_adc_conversion_applied_packets`, `pressure_adc_missing_calibration_packets`로 변환·보정 적용 여부를 확인한다.
5. 웹/API 조회는 장치 토큰이 아니라 사용자 로그인 쿠키로 `GET /api/realtime`을 호출한다.

```bash
# 같은 네트워크의 다른 터미널에서 간단 확인(토큰 실값은 환경변수로)
export BASE=http://<SERVER_IP>:8000
curl -s "$BASE/api/health"
curl -s -X POST "$BASE/api/sensor/packets" \
  -H "X-Device-Token: $WALKCARE_DEVICE_TOKEN" -H 'Content-Type: application/json' \
  --data @packet-left.json
```

## 12. 연결 실패 시 확인 순서

- `device_auth_failed`(401): 서버와 펌웨어의 `WALKCARE_DEVICE_TOKEN`/`X-Device-Token` 값이 같은지 확인한다. 값은 로그에 출력하지 않는다.
- `device_token_unconfigured`(503): 서버를 `WALKCARE_DEVICE_TOKEN` 없이 실행했다.
- 연결 거부/타임아웃: 서버 `--host 0.0.0.0`, PC IP·포트, 같은 Wi-Fi, 방화벽, `curl $BASE/api/health`를 순서대로 확인한다.
- `session_not_found`(404): 패킷 전에 `/api/sensor/sessions`로 같은 `session_id`를 등록했는지 확인한다.
- `invalid_sensor_packet`(400): 행이 정확히 11칸인지, 3·4번째가 null인지, `rel_ms≥0`, `seq≥0`, `side`가 left/right인지, `mpu6050_lsb` 사용 시 `mpu6050_accel_range_g`·`mpu6050_gyro_range_dps`를 보냈는지 확인한다.
- `session_mismatch`(409): 같은 세션 ID를 다른 참여자/기기 쌍/소스로 재등록했는지 확인한다.
- `display.state="calibration_required"`: 보정 API 제출 여부, 좌우 모두 `calibrated`인지, ADC 무부하/착용 값이 존재하고 서로 다른지 확인한다.
- `ml_window.reason="sensor_sync_mismatch"`: 좌우 `t0_ms`/`rel_ms` 정렬, 두 보드의 시각 동기화, 한쪽 지연·패킷 누락을 확인한다.
- `ml_window.reason="insufficient_window"`: 각 발 최근 2초에 50Hz 샘플 100개(약 2초)가 쌓였는지, 1초 패킷 50행이 실제로 전송되는지 확인한다.
- `quality="insufficient"`: 누락 100ms 구간, 미착용/측정 중단, 중복 키 충돌, ADC 보정 미완료 여부를 `reasons`에서 확인한다.

## 13. 배선·확정 전 체크리스트(하드웨어 담당자)

- [ ] ESP32-C3 Super Mini 2개 각각에 MPU-6050 1개, FSR402 2개를 연결하고 I2C 주소 충돌이 없는지 확인
- [ ] FSR402 2개는 보드의 ADC1 지원 핀에 각각 연결(핀 번호·감쇠는 하드웨어 팀 확정, 서버는 가정하지 않음)
- [ ] 좌우 보드의 `side`, `device_id`, `boot_id`, `device_pair_id`, 세션 ID 규칙 확정
- [ ] MPU-6050 풀스케일 범위 설정 확정 후 패킷의 `imu_units`·범위 필드와 일치시키기
- [ ] 좌우 보드 시각 동기화 방법(NTP 등)과 같은 `t0_ms` 정렬 확인
- [ ] 실제 무부하/착용 ADC 값과 gyro bias·accel offset/scale 측정 후 보정 API 제출
- [ ] 50Hz 샘플링, 1초 50행 전송, Wi-Fi 재전송 시 같은 `boot_id`·`seq` 유지 확인
- [ ] `/api/realtime`에서 `pressure_adc_missing_calibration_packets=0`, `ml_window.valid=true`, `gait_features`가 채워지는지 확인


## 14. FSR402 2kgf·12bit ADC 포화 처리

### 14.1 ADC 입력 검증
- `pressure_mode:"adc"`: 행 인덱스 1(heel), 2(ball) 각각 0.0~4095.0. 0과 4095는 정상 허용, 범위 밖/음수는 400.
- `pressure_mode:"normalized"`: 값은 이미 0~1 정규화 입력으로 보고 ADC 범위검증·ADC 보정·kgf 환산을 하지 않는다.
- 무게(kgf)나 체중 비율은 계산하지 않는다. `relative_contact_intensity`는 무부하/착용 보정 기준 상대 강도이며 포화 시 1로 클리핑될 수 있다.

### 14.2 센서별 독립 포화 감시
- 대상: 왼발 heel, 왼발 ball, 오른발 heel, 오른발 ball 4개 센서. 각 센서에 대해 `raw_adc`, `relative_contact_intensity`, `upper_limit_reached`(4095), `lower_limit_reached`(0), `saturation_direction`, `saturation_count/ratio`, `current/max_saturation_duration_ms`, `saturation_quality`, `contact_timing_reliable`를 관리한다.
- 방향은 실제 보정값으로 결정한다: `adc_worn > adc_unloaded`이면 `increasing`(4095가 포화 의심 방향), `adc_worn < adc_unloaded`이면 `decreasing`(0이 포화 의심 방향). 기준값이 없거나 같으면 `direction_unknown`이며 보정 미완료로 처리한다.
- ADC 상한(4095)/하한(0) 도달은 **ADC 레일 도달**일 뿐, 센서 자체의 물리적 포화나 고장을 확정하지 않는다.
- 단발성 포화(`brief_saturation`): 포화 의심 지속 시간 < 1000ms이고 비율 < 10%. 고장이나 규칙 중단으로 처리하지 않는다.
- 장시간/반복 포화(`saturation_suspected`): 최대 연속 포화 ≥ 1000ms 또는 포화 비율 ≥ 10%(시연·검증용 잠정 기준). 이때 해당 센서가 속한 발의 접촉·해제 시점 신뢰도를 false로 하고, 그 발의 걸음 수·접지 시간·같은 발 간격·뒤꿈치→발볼 시간과 교차 지표(비대칭·양발 번갈아 간격)는 null/판정 보류한다. `rule_available=false`, `quality=insufficient`, `model_rule.comparison=unavailable`이 된다.
- 규칙 결과가 신뢰 불가여도 **IMU 12채널 CNN-LSTM은 계속 독립 추론**한다. 모델-규칙 비교는 “불일치”가 아니라 “비교 불가”다.
- 실제 접촉·해제 시점을 여전히 신뢰할 수 있는 순간 포화에서는 기존 보행 특징 계산을 계속 유지한다.

### 14.3 센서별 원시 ADC 분포 통계
`snapshot.pressure_sensors.sensors.{left|right}.{heel|ball}.raw_stats`에 다음 구간별 `count,min,max,mean,std,p01,p05,p25,p50,p75,p95,p99`를 제공한다(백분위는 64구간 히스토그램 근사).

- `overall`: 전체 ADC 샘플
- `unloaded`: 보정 후 상대 강도 ≤ 0.05(무부하)
- `light`: 0.05 < 상대 강도 ≤ 0.30(약한 접촉)
- `loaded`: 상대 강도 > 0.30(일반 착용/접촉)
- `walking`: 걸음이 검출된 유효 창의 샘플(실제 보행 중 분포)

값이 없는 구간은 count 0과 null 통계로 표시하며 0으로 채우지 않는다.

### 14.4 포화 이후 정상 복구 기준
- 세션 전체 최대 포화 시간·누적 포화 횟수/비율은 **이력**으로만 유지하고, 현재 센서 신뢰도는 `current_saturation_duration_ms`, 최근 구간(`recent_window_ms`, 기본 10초)의 `recent_saturation_ratio`, 복구 상태로 판단한다.
- 장시간/반복 포화 후에는 `recovery_normal_ms`(기본 3000ms, 시연용) 이상 연속 정상 샘플과 `release_after_saturation`(접촉 해제, 상대 강도 ≤ `recovery_release_intensity` 기본 0.30) 확인 시 `recovery_state="recovered"`, `recovered_after_saturation=true`, `contact_timing_reliable=true`로 복귀한다. 복구 전 창은 측정 불충분으로 분리되어 걸음·접지 지표를 새로 집계하지 않으며, 포화 중 놓친 걸음은 복원하지 않는다.
- 환경변수: `WALKCARE_PRESSURE_RECOVERY_NORMAL_MS`, `WALKCARE_PRESSURE_RECOVERY_RELEASE_INTENSITY`, `WALKCARE_PRESSURE_RECENT_WINDOW_MS`, `WALKCARE_PRESSURE_SATURATION_LONG_MS`, `WALKCARE_PRESSURE_SATURATION_RATIO_WATCH`, `WALKCARE_PRESSURE_SATURATION_RATIO_MIN_SAMPLES`. 기본값은 `basis="demo_unvalidated"` 시연용이며 실측 기준으로 확정하지 않는다.

## 15. 팀원 CSV/9칸 samples 형식과 기존 v1 형식 차이 (오프라인 변환·dry-run)

팀원 형식 문서(`센서데이터_형식.md`)와 합성 예시(`imu_example.csv`, `fsr_example.csv`)는 **형식 설명용**이며 실측 데이터 등록·학습·성능 평가·일별 기준선에 사용하지 않는다. 서버 라우트/인증/발표 DB는 변경하지 않았다.

### 15.1 형식 차이
- 팀원 CSV: `imu` 파일은 `t_ms,ax,ay,az,gx,gy,gz`, `fsr` 파일은 `t_ms,fsr_heel,fsr_ball`로 분리되며 같은 발·같은 기록의 `t_ms`로 대응한다(행 번호 대응 금지). UTF-8 BOM·`#` 주석을 처리하고 빈칸은 결측(None), 실제 0은 0으로 보존한다.
- 팀원 `POST /ingest/batch`의 `samples`는 9칸 `[t, ax, ay, az, gx, gy, gz, fsr_heel, fsr_ball]`이고, 기존 서버 `POST /api/sensor/packets`의 `rows`는 11칸 `[rel_ms, heel, ball, null, null, ax, ay, az, gx, gy, gz]`다. 두 형식은 `app/sensor_csv.py`에서 명시적으로 변환하며 기존 v1 검증기(`slipper.py`)는 약화하지 않았다.
- `t_ms`는 기록 시작 후 경과 ms다. 1초 묶음 시작(`floor(t_ms/1000)*1000`)을 빼 `rel_ms`로 변환한다(예: `1120 → rel_ms 120`). 공통 절대 시작 시각(`t0_ms`)이 없으면 Unix 기준 `t0_ms`를 임의로 만들지 않으며, 보드별 부팅 후 경과 시간이 같다는 것만으로 좌우 동기화가 확인됐다고 보지 않는다.
- 변환 메타데이터 제안: `imu_units="mpu6050_lsb"`, `mpu6050_accel_range_g=8`, `mpu6050_gyro_range_dps=500`, `pressure_mode="adc"`. 서버는 가속도 `/4096×9.80665`(m/s²), 각속도 `/65.5×π/180`(rad/s)을 1회만 변환한다. `imu_calibrated`는 펌웨어 보정 여부를 확인하기 전까지 true로 단정하지 않는다.
- FSR402는 뒤꿈치 GPIO3, 엄지쪽 발볼 GPIO4, ADC 0~4095(합성 예시 기준)이며 현장 보정값·kgf 환산은 하지 않는다.
- 결측 IMU 행(예: `t_ms=740`, FSR 5·7 동시 존재)은 v1 필수 IMU 칸 null 금지 때문에 변환 불가 행으로 별도 보존하고 그 구간을 불완전으로 표시한다. 0 채움·시간 이동·이전 샘플 보간은 하지 않는다.

### 15.2 합성 예시 dry-run 결과
- 두 파일 각각 150행, t_ms 0~2980ms, 20ms 간격(50Hz). 1초 묶음별 v1 변환 가능 행 `49 / 50 / 50`, 총 149행 변환·1행(740ms) 보존.
- 첫 행 변환 결과: `[0, 5, 2, null, null, 130, -49, 4026, -13, 14, -7]`.
- 첫 주기 진단: 발볼 FSR ADC가 680ms에 74로 하강(700ms 3), 각속도 크기는 700ms 0.487rad/s → 720ms 1.071rad/s로 0.5rad/s를 처음 초과(40ms 차). 기존 규칙은 접촉 중에만 각속도를 보므로 발을 뗀 뒤 회전이 발생하면 누락 가능성이 있다. **실제 센서 기록 전에는 문턱값·판정 규칙을 변경하지 않는다.**
- 오른발 파일이 없으므로 양발 CNN-LSTM 추론, 좌우 비대칭, 30초 특징 분석은 미실시다(기존 2초 CNN-LSTM 추론 주기·28일 기준선과 별개).

### 15.3 dry-run 명령
```bash
.venv/bin/python csv_dry_run.py \
  --imu ~/Downloads/imu_example.csv \
  --fsr ~/Downloads/fsr_example.csv --side left
```
- 네트워크·서버·DB·모델을 호출하지 않는 오프라인 명령이다. `--right-imu`, `--right-fsr`를 함께 주면 양발 공통 2초·시각별 유효 12채널 구조만 추가 확인한다(모델 추론은 하지 않음).

### 15.4 펌웨어 담당자에게 확인할 Wi-Fi 패킷 항목
- 실제 요청 전체 본문 구조(현재 팀원 문서에는 `samples` 9칸만 확인됨): HTTP 경로, Content-Type, 인증 헤더/토큰 전달 방식
- `session_id`, `device_pair_id`, `participant_id`, `side`, `device_id`, `boot_id`, `seq`, `t0_ms` 값 규칙
- 좌우 공통 절대 시작 시각(`t0_ms`) 기준과 보드 간 시간 동기화 방식(부팅 경과 시간 외에 NTP/RTC 등)
- 패킷 최상위 메타 전달 가능 여부: `format_version`, `imu_units`, `mpu6050_accel_range_g`, `mpu6050_gyro_range_dps`, `pressure_mode`, `imu_calibrated`
- 펌웨어에서 gyro bias/accel offset·scale 보정을 수행하는지 여부(서버 보정 중복 방지)
- 결측 IMU 샘플을 JSON에서 `null`로 보내는지, 행 생략인지, 1초 묶음 행 수(50행)와 seq/t0_ms 규칙
- FSR GPIO3/4·ADC 0~4095 및 분압 방향, 포화 시 동작(값 유지 여부)
- 전송 주기·재전송 시 `boot_id`/`seq` 유지 규칙

### 15.5 좌우 비동기 도착·고정 시간축 (추가)
- 같은 1초 구간의 좌우 패킷은 `t0_ms`를 동일하게 보내야 하며, 서버는 `t0_ms+980ms`를 해당 패킷의 정상 종료 슬롯으로 고정해 2초 100슬롯을 검사한다. 마지막/첫 샘플이 양발 모두 누락되어도 격자가 이동하지 않는다.
- ±8ms 이내 타임스탬프 지터는 허용하고 실제 시각은 보존한다(±9ms 이상 보류).
- 좌우 패킷 도착 시각은 달라도 된다. 한쪽만 도착하면 같은 `t0_ms`의 반대 발 패킷을 기다리며 pending 상태가 되고, 양쪽이 확보되면 1회만 추론한다. 허용 대기 시간은 `WALKCARE_REALTIME_PEER_WAIT_MS`(기본 2000ms)로 설정하며 초과 시 측정 불충분, 실제 연결 끊김은 별도 `disconnected`로 표시한다.
