# 슬리퍼 펌웨어 사용 설명서 — ESP32-C3 Super Mini

> 대상 위치: `telescopefish-backend-v3/firmware/`
> 기준 문서: `docs/api-db-spec.md`의 `POST /ingest/batch`, `docs/prompts/P01-firmware-sensor.md`·`P02-firmware-send.md`·`P03-firmware-events.md`
> 펌웨어 버전: `1.0.0` (P01 센서 읽기 + P02 1초 묶음 전송 + P03 엣지 이벤트·1분 통계·무동작 신호)

## 0. 현재 상태 (먼저 읽을 것)

- **구현 완료(문서·PC 시험·컴파일 기준):** 50Hz 센서 측정, 1초(50행) 묶음 JSON, Wi-Fi/NTP, 최근 묶음 보관·재전송, 좌우 설정 분리, MPU 실패 시 `null`, 엣지 이벤트 3종, 1분 통계, `no_motion` 신호.
- **실제 보드 미검증:** 이 환경에는 ESP32-C3 보드·MPU-6050·FSR402가 없어 **업로드·센서 실측·Wi-Fi 실통신·배터리 지속 시간은 확인하지 못했다.** 9절의 체크리스트를 사람이 보드에서 확인해야 한다.
- **v3 서버 상태:** 이 펌웨어를 작성한 시점의 `server/`에는 B01-A 데이터베이스 기반(마이그레이션·마이그레이터)만 있고 `/api/v1/ingest/batch` FastAPI 라우트는 아직 들어 있지 않았다. 따라서 펌웨어는 `docs/api-db-spec.md`의 수신 계약에 맞춰 만들었고, 로컬에서는 `firmware/tools/mock_ingest_server.py`로 같은 응답 형식을 시험했다. 서버 라우트가 배포되면 6절의 필드 표를 기준으로 실연동을 확인한다.
- **컴파일 검증:** `arduino-cli` + `esp32:esp32@3.3.12`, FQBN `esp32:esp32:esp32c3:CDCOnBoot=cdc`에서 정상 모드·`SENSOR_TEST=1` 모드 모두 경고 0개로 컴파일됐다(8절).

## 1. 구성 파일

| 파일 | 역할 |
|---|---|
| `slipper/slipper.ino` | 진입점. `setup()`에서 센서 초기화·작업 생성, `measureTask`가 50Hz 측정·묶음 생성 |
| `slipper/config.h` | 핀·I2C 주소·샘플링·재시도·임시 엣지 기준값을 한곳에 모음 |
| `slipper/sensors.h` | MPU-6050 레지스터 직접 제어(외부 라이브러리 없음), FSR 4회 평균, 재초기화 |
| `slipper/gait.h` | P03 엣지 이벤트·1분 통계·`no_motion`. Arduino 헤더 없는 순수 C++ |
| `slipper/batch.h` | 묶음 구조체, 30개 고정 보관함, JSON 직렬화, 서버 응답 분류(순수 C++) |
| `slipper/uplink.h` | Wi-Fi 재연결, NTP 기준점, HTTP(S) 전송, 재시도·backoff, 상태 로그 |
| `slipper/secrets.example.h` | 복사해서 `secrets.h`로 만들 빈 설정 예시. 실제 `secrets*.h`는 git에 올리지 않음 |
| `slipper/secrets.left.h`, `secrets.right.h` | 양발 로컬 전용 설정(생성 파일, gitignore 대상). `secrets.h`는 현재 왼발 설정 |
| `tests/test_gait.cpp` | 합성 신호로 P03 8개 조건 + 경계 조건 시험 |
| `tests/test_batch.cpp` | 합성 묶음으로 JSON·보관함·응답 분류 시험 |
| `tools/mock_ingest_server.py` | v3 수신 계약을 흉내 내는 로컬 목 서버(실제 서버 아님, 메모리만 사용) |
| `.gitignore` | `slipper/secrets*.h`(예시 제외), 빌드 산출물 제외 |

`SENSOR_TEST=0`(정상)이면 `uplink.h`는 컴파일에 포함되지 않아 Wi-Fi 코드가 측정 모드에 들어가지 않는다.

## 2. 하드웨어와 배선

한 짝(한 발) 기준이며 왼발·오른발 회로와 코드는 같다.

| 부품 | 연결 |
|---|---|
| 보드 | ESP32-C3 Super Mini (USB-C). Arduino IDE 보드 설정 `ESP32C3 Dev Module` |
| MPU-6050 (GY-521) | VCC→3V3, GND→GND, SDA→GPIO6, SCL→GPIO7, AD0 미연결(주소 `0x68`) |
| FSR402 뒤꿈치 | 3V3 → FSR → GPIO3, GPIO3 → 10kΩ → GND |
| FSR402 엄지 쪽 발볼 | 3V3 → FSR → GPIO4, GPIO4 → 10kΩ → GND |
| 전원 | USB-A 보조배터리 + A-to-C 케이블. 리튬폴리머 배터리를 직접 연결하지 않는다 |

- ADC는 12비트(0~4095), 두 FSR 핀 모두 `ADC_11db` 감쇠다. 세게 누를수록 ADC가 커지고 4095 근처에서 포화될 수 있다. **포화값을 고치지 않고 그대로 보낸다.**
- I2C는 400kHz, `Wire.setTimeOut(8)`(10ms 이하). MPU 가속도는 ±8g(4096 LSB/g), 자이로는 ±500°/s(65.5 LSB/(°/s)), DLPF 약 44Hz, 샘플레이트 50Hz로 설정한다.
- 보드·MPU·FSR 배치는 앞선 브레드보드 배선도(`Farming/docs/hardware/slipper-wiring.svg`)와 같은 핀이다: ESP32 왼쪽 e열 1~8행 = GPIO 5,6,7,8,9,10,20,21, 오른쪽 f열 1~8행 = 5V,G,3.3,4,3,2,1,0. MPU SDA=GPIO6, SCL=GPIO7, FSR 뒤꿈치=GPIO3, 발볼=GPIO4.
- Wi-Fi는 **2.4GHz 휴대폰 핫스팟**을 쓴다. 5GHz만 켜면 ESP32-C3가 연결하지 못한다.
- 보조배터리 중에는 전류가 작으면 스스로 꺼지는 제품이 있다. 1시간 연속 동작을 미리 확인한다.

## 3. 준비: 보드 패키지·설정 파일·업로드

### 3-1. Arduino IDE로 처음 설치하는 사람

1. Arduino IDE 2.x를 설치한다.
2. **파일 → 환경설정 → 추가 보드 매니저 URL**에 아래를 넣는다.
   `https://espressif.github.io/arduino-esp32/package_esp32_index.json`
3. **툴 → 보드 → 보드 매니저**에서 `esp32`를 검색해 Espressif Systems의 **ESP32 보드 패키지 3.x**를 설치한다(이 저장소 검증은 3.3.12).
4. **툴 → 보드 → esp32 → ESP32C3 Dev Module**을 고른다.
5. **툴** 메뉴에서:
   - `USB CDC On Boot: Enabled`
   - `CPU Frequency: 160MHz` (기본값으로 충분)
   - 나머지 Flash/Partition은 보드 기본값으로 둔다. (정상 모드 컴파일 크기 1,150,553B = 기본 프로그램 공간의 87%, 전역 변수 83,136B = 25%.)
6. `firmware/slipper/secrets.example.h`를 같은 폴더의 `secrets.h`로 복사하고 3-2절 값을 채운다.
7. Arduino IDE에서 `firmware/slipper/slipper.ino`를 연다. 같은 폴더의 `.h` 파일들이 자동으로 함께 컴파일된다.
8. 보드를 USB-C로 연결하고 포트를 고른 뒤 업로드한다.

**업로드가 안 될 때:** 보드의 **BOOT 버튼을 누른 채 USB-C를 연결**하고(또는 BOOT를 누른 채 RESET을 짧게 눌렀다가 BOOT를 뗌) 포트를 다시 골라 업로드한다. 업로드 후에는 RESET을 한 번 누르거나 USB를 다시 연결한다.

### 3-2. `secrets.h` 설정

`secrets.example.h`를 복사해 `secrets.h`를 만든 뒤 아래를 채운다. **`secrets*.h`는 `.gitignore` 대상이며 실제 비밀번호·기기 키를 git·문서·시리얼 로그에 남기지 않는다.**

| 이름 | 뜻 | 예 |
|---|---|---|
| `WIFI_SSID` | 2.4GHz 핫스팟 이름 | (팀 핫스팟 이름) |
| `WIFI_PASS` | 핫스팟 비밀번호 | (팀 핫스팟 비밀번호) |
| `SERVER_URL` | **전체 엔드포인트 URL**. 기본 주소가 `https://<서비스>.onrender.com/api/v1`이면 `/ingest/batch`까지 붙인다 | `https://<서비스>.onrender.com/api/v1/ingest/batch` 또는 로컬 `http://192.168.0.10:8014/api/v1/ingest/batch` |
| `DEVICE_ID` | 서버 `devices.device_id`와 같은 문자열 | 왼발 `SL01-L`, 오른발 `SL01-R` |
| `SIDE` | `'L'` 또는 `'R'` (작은따옴표 문자) | `'L'` |
| `DEVICE_KEY` | 서버에 등록한 기기 키. 헤더 `X-Device-Key`로만 전송 | (팀이 정한 키) |
| `ROOT_CA` | `https://` 루트 CA 인증서 PEM. 비워 두면 검증을 끄고 부팅 때마다 경고 | `"-----BEGIN CERTIFICATE-----\n...\n-----END CERTIFICATE-----\n"` |

- 같은 펌웨어를 두 보드에 올리고 **`secrets.h`의 `DEVICE_ID`·`SIDE`·`DEVICE_KEY`만 바꾼다.** 서버가 `device_id`로 대상자·발을 식별하므로 두 보드의 `DEVICE_ID`가 겹치면 안 된다.
- **현재 LAN IP·수신 서버 키에 자동 맞춤(Farming 루트에서):**
  ```bash
  source v3_runtime/env.sh
  .venv/bin/python telescopefish-backend-v3/gps/tools/sync_device_config.py --ip "$(ipconfig getifaddr en0)" --port 8014
  ```
  - `v3_runtime/env.sh`의 `DEVICE_KEYS`(8101 v3와 8014 시험 서버가 함께 쓰는 값)를 읽어 `secrets.left.h`(SL01-L/'L')·`secrets.right.h`(SL01-R/'R')·`secrets.h`(왼발 기본)를 다시 만든다. 비밀값은 출력하지 않고 일치 여부만 보여준다(파일 권한 600).
  - 핫스팟이 바뀌어 노트북 IP가 달라지면 이 명령을 다시 실행한다.
  - **왼발 업로드:** `cp secrets.left.h secrets.h` 후 컴파일·업로드. **오른발 업로드:** `cp secrets.right.h secrets.h` 후 컴파일·업로드. 업로드 후 `secrets.h`는 왼발 설정으로 되돌려 둔다.
- `SERVER_URL`은 `http://`(노트북 시험)와 `https://`(배포)를 모두 받는다.
- `https://`에서 `ROOT_CA`가 비어 있으면 `setInsecure()`로 연결하고 부팅 시 `# WARN https:// with empty ROOT_CA: certificate verification disabled`를 출력한다. **배포 시에는 반드시 `ROOT_CA`를 채운다.**

### 3-3. arduino-cli로 컴파일·업로드

```bash
# 최초 한 번 (이 환경에서 검증한 버전)
arduino-cli core update-index
arduino-cli core install esp32:esp32@3.3.12

cd telescopefish-backend-v3

# secrets.h를 만든 뒤 컴파일 (정상 모드)
arduino-cli compile --fqbn esp32:esp32:esp32c3:CDCOnBoot=cdc firmware/slipper

# 업로드 (포트는 환경에 맞게)
arduino-cli upload --fqbn esp32:esp32:esp32c3:CDCOnBoot=cdc -p /dev/cu.usbmodemXXXX firmware/slipper
```

- `secrets.h`가 없으면 컴파일이 아래처럼 **의도적으로 실패**한다:
  `#error "firmware/slipper/secrets.h 가 없습니다. secrets.example.h를 복사해 Wi-Fi·서버 주소·기기 ID·기기 키를 채우세요."`
- `SENSOR_TEST=1`로 컴파일하려면 `config.h`의 `#define SENSOR_TEST 0`을 `1`로 바꾸거나 아래처럼 임시 플래그를 준다:
  `arduino-cli compile --fqbn esp32:esp32:esp32c3:CDCOnBoot=cdc --build-property 'compiler.cpp.extra_flags=-DSENSOR_TEST=1' firmware/slipper`

## 4. 센서 확인·기준값 측정 모드 (`SENSOR_TEST 1`)

### 4-1. 실행과 출력

1. `config.h`에서 `SENSOR_TEST`를 `1`로 바꾸고 다시 컴파일·업로드한다. (최종 배포 기본값은 `0`이다. P01 단계의 기본값 1과 다른 부분이다.)
2. 시리얼 모니터를 **115200bps**로 연다. Wi-Fi·NTP·서버 전송은 하지 않는다.
3. 부팅 직후 `#` 점검 줄이 나온다:
   - `# fw=1.0.0 mode=SENSOR_TEST ...`
   - `# i2c found: 0x68`
   - `# mpu addr=0x68 who_am_i=0x68(ok) regs_verified=yes healthy=yes`
   - 설정한 레지스터와 다시 읽은 값(`PWR_MGMT_1`, `CONFIG`, `SMPLRT_DIV`, `GYRO_CONFIG`, `ACCEL_CONFIG`)
4. 다음 헤더와 20ms마다 CSV 한 줄이 나온다:
   ```text
   t_ms,ax,ay,az,gx,gy,gz,fsr_heel,fsr_ball
   12345,78,-21,4052,6,-20,4,1830,240
   12365,76,-22,4047,8,-19,5,1902,260
   ```
   MPU를 읽지 못한 행은 IMU 여섯 칸이 빈칸이다: `12405,,,,,,,1840,250`. **0으로 채우지 않는다.** FSR 값은 계속 나온다.
5. 10초마다 `# STAT ...` 줄이 나온다: 측정 행 수, 기대 행 수, 간격 최소/최대(µs), MPU 실패 수, 출력 큐가 차서 버린 줄 수, 뒤꿈치·발볼 최소/최대.
6. CSV로 저장하려면 시리얼 모니터의 로그 저장 기능을 쓰거나, `arduino-cli monitor -p <포트> -c baudrate=115200 > capture.log`로 받은 뒤 `grep -v '^#' capture.log > slipper.csv`로 `#` 줄을 뺀다. 헤더 줄부터 그대로 CSV가 된다.

### 4-2. 센서별 확인 표

| 확인 | 정상이면 | 안 바뀌면 볼 곳 |
|---|---|---|
| 슬리퍼를 평평하게 가만히 둠 | `ax,ay,az`를 합친 가속도 크기 `sqrt(ax²+ay²+az²)`가 약 **4096** (±8g 기준). 손으로 기울이면 세 축 값이 바뀜 | MPU 전원(3V3/GND), SDA=GPIO6·SCL=GPIO7, I2C 주소 `0x68`, `# mpu ... healthy=yes` |
| 뒤꿈치를 누름 | `fsr_heel`만 오름(가볍게 누르면 수백, 세게 누르면 4095 근처) | 뒤꿈치 FSR의 3V3→FSR→GPIO3→10kΩ→GND, GPIO3 납땜 |
| 발볼을 누름 | `fsr_ball`만 오름 | 발볼 FSR의 3V3→FSR→GPIO4→10kΩ→GND, GPIO4 납땜 |
| MPU 선을 뺌 | IMU 여섯 칸이 빈칸, `# STAT`의 `mpu_fail` 증가, FSR 두 값은 계속 출력 | I2C 배선. 20회 연속 실패 후 1초에 한 번 재초기화를 시도하고, 다시 꽂으면 다음 재초기화에서 살아남 |

### 4-3. 엣지 기준값 정하기 (임시값을 실측에 맞게 고치기)

`config.h`의 `HEEL_ON 800`, `HEEL_OFF 400`, `BALL_ON 800`, `BALL_OFF 400`, `WORN_ON 300`은 **측정으로 정한 값이 아닌 임시값**이다. 아래 순서로 CSV를 보고 바꾼다.

1. **발을 든 상태**에서 10초 기록 → `fsr_heel`, `fsr_ball`의 최댓값을 적는다(보통 수십 이하).
2. **서 있는 상태**에서 10초 기록 → 두 값의 최솟값을 적는다. `ON` 기준은 1번 최댓값보다 크고 2번 최솟값보다 작게 잡는다.
3. **걷는 상태**에서 10초 기록 → 발이 떨어질 때의 값(최솟값)과 딛을 때의 값(최댓값)을 본다. `OFF` 기준은 1번 최댓값보다 크고 발을 뗀 때의 값보다 작게 잡아, 기준 근처에서 채터링하지 않게 한다. `ON > OFF`를 유지한다.
4. `WORN_ON`은 “발을 얹고 있으면 켜지고, 벗어 두면 꺼지는” 값으로 정한다. 현재 `WORN_MIN_MS 3000`, `NO_MOTION_S 120`, `STILL_ACCEL_SPAN_G 0.08`, `STILL_GYRO_ABS_DPS 10`도 임시값이며 `config.h`에 모여 있다.
5. 기준값을 바꾼 뒤에는 같은 CSV로 20걸음 관찰값과 펌웨어 이벤트·걸음 수가 맞는지 다시 본다. 기준값을 바꾸면 서버의 개인 기준선도 다시 모아야 한다.

## 5. 정상 모드 (`SENSOR_TEST 0`)

- 부팅하면 `# slipper firmware boot`, `# fw=... mode=UPLINK`, I2C·MPU 점검 줄, `# uplink boot=<랜덤> device_id=SL01-L side=L server=http|https`가 나온다. **Wi-Fi 비밀번호와 `DEVICE_KEY`는 출력하지 않는다.**
- Wi-Fi가 붙으면 `# wifi: connected rssi=...`, NTP 기준점이 잡히면 `# clock: ntp synced; next batch uses ntp`가 나온다. NTP가 안 되면 계속 `uptime`으로 보낸다.
- 10초마다 `# NET ...` 한 줄:
  `wifi`, `rssi`, `clock`, `last_seq`, `queued`(대기+전송 중), `inflight`, 성공(`ok`), 중복(`dup`), 재시도(`retry`), 버림(`drop`, 내역 `ring/json/400`), 최근 HTTP 코드(`http`), 남은 힙(`heap`), 최소 힙(`min_heap`), 측정 간격 최댓값(`max_dt_ms`), MPU 실패 누계(`mpu_fail`).
- 전송 결과마다 `# ack seq=... stored|duplicate server_ms=...`, `# retry seq=... HTTP ... (wait ...ms)`, `# drop seq=...`가 나온다. 로그가 너무 길면 시리얼을 끄거나 `STATUS_LOG_INTERVAL_MS`를 조정한다.
- 정상 연결이면 1분에 묶음 59~60개가 들어간다. 측정이 20ms마다 정확히 50개씩이면 60개지만, 첫 묶음 시작·NTP 전환·네트워크 지연에 따라 58~60개 범위가 정상이다.

## 6. v3 수신 명세(`POST /ingest/batch`)와 필드 대응

요청: `POST <SERVER_URL>` (예: `https://<서비스>.onrender.com/api/v1/ingest/batch`), 헤더 `Content-Type: application/json`, `X-Device-Key: <DEVICE_KEY>`.

| JSON 필드 | 펌웨어 값 | 설명 |
|---|---|---|
| `device_id` | `DEVICE_ID` | `SL01-L`/`SL01-R` 등 서버 `devices.device_id`와 일치 |
| `side` | `SIDE` | `L` 또는 `R` |
| `fw` | `FW_VERSION` | `1.0.0` |
| `boot` | 부팅 때 `esp_random()` 1회 | 부팅마다 새 32비트 난수. 재부팅 후 `seq` 재시작과 함께 중복 판정 키 |
| `hz` | `50` | 고정 |
| `seq` | 부팅 후 1부터 1씩 증가 | 묶음(50행)마다 하나. 재전송해도 같은 값 |
| `t0_ms` | 첫 샘플 시각 | `clock=ntp`면 epoch ms, `uptime`이면 부팅 후 경과 ms |
| `clock` | `"ntp"` 또는 `"uptime"` | 한 묶음 안에서는 바뀌지 않음 |
| `rssi` | 묶음 시작 때 캐시한 Wi-Fi RSSI | 연결 전이면 0 |
| `samples` | 50행(마지막 묶음은 다음 묶음이 완성될 때 전송) | 각 행 `[t, ax, ay, az, gx, gy, gz, fsr_heel, fsr_ball]` |
| `samples[][0]` `t` | 묶음 첫 행 기준 실제 ms | `0, 20, 40, ...`처럼 보이지만 20의 배수로 강제하지 않고 `esp_timer` 실제 차이를 내림한 값 |
| `samples[][1..6]` | MPU-6050 원시 정수 | ±8g·±500°/s 설정의 원시값. 변환하지 않음. MPU 실패 행은 여섯 값 모두 `null` |
| `samples[][7..8]` | FSR ADC 4회 평균 | 0~4095 정수, 포화 포함 그대로 |
| `events` | 이 묶음에서 발생한 엣지 이벤트 | `{"type":"heel_strike"|"ball_load"|"toe_off","t":<t0 기준 ms>}`. 없으면 `[]` |
| `minute` | 1분이 끝난 묶음에만 객체, 아니면 `null` | `{"start_ms":..., "steps":..., "still_s":0..60, "worn":true|false}` |
| `alert` | `no_motion`이 처음 발생한 묶음에만 객체, 아니면 `null` | `{"type":"no_motion","still_s":<연속 무동작 초>}` |

- 묶음 크기는 최대 50행(1초)이며 샘플 수 상한 60행 이내다. `t`는 0~1999 범위다.
- P02 단계에서는 `events:[]`, `minute:null`, `alert:null`이었지만, 이 펌웨어는 P03까지 포함하므로 P03 규칙대로 채운다.
- `server_ms` 응답은 로그(`# ack ... server_ms=...`)에만 쓰고 펌웨어 시계를 되돌리거나 앞당기는 데 쓰지 않는다.

### 6-1. 서버 응답별 처리

| 응답 | 펌웨어 처리 |
|---|---|
| `200` + `stored:true, duplicate:false` | 성공. in-flight 비움, backoff를 1초로 초기화 |
| `200` + `stored:true, duplicate:true` | 이미 받은 묶음. 성공과 같이 비움(재전송 중단), `dup` 증가 |
| `200` + `stored:false` (동의 철회 등) | 다시 보내지 않고 버림. `# drop seq=... stored=false (consent withdrawn)` |
| `400` + 오류 `code` | 그 묶음만 버리고 `seq`·오류 코드 로그. 뒤 묶음은 계속 |
| `401`/`403` | 묶음을 남겨 두고 **5초 뒤** 재시도. `DEVICE_KEY` 확인 로그 |
| `429`, `5xx`, 시간 초과, 연결 실패 | 묶음을 남겨 두고 **1→2→4→8초** 간격으로 재시도(성공하면 1초로 초기화) |
| `200`인데 본문을 해석할 수 없음 | 성공으로 단정하지 않고 backoff 재시도(`retry` 증가) |

### 6-2. 좌우·시간·중복·누락 처리

- **좌우 구분:** 보드마다 `DEVICE_ID`/`SIDE`/`DEVICE_KEY`가 다르고, 서버는 `(device_id, boot, seq)`로 중복을 판정한다. 한 보드가 두 발을 보내지 않는다.
- **시간 동기화:** Wi-Fi 연결 후 `configTime`으로 SNTP를 시작하고, epoch가 유효해지면 그 순간의 `gettimeofday` epoch ms와 `esp_timer_get_time()`을 기준점으로 한 번 저장한다. 이후 `t0_ms`는 `기준 epoch + (현재 esp_timer − 기준 esp_timer)`로 계산한다. NTP가 없으면 `uptime`으로 보내고 서버가 수신 시각 기준으로 보정한다. NTP 기준점은 부팅 후 한 번만 잡으므로 **묶음 사이에 시각이 거꾸로 가지 않는다.** NTP가 늦게 잡히면 이미 보관 중인 `uptime` 묶음의 `clock`/`t0_ms`는 바꾸지 않고, 다음 새 묶음부터 `ntp`를 쓴다. 시계 모드가 바뀌는 묶음 경계에서는 진행 중이던 부분 분·초 집계를 버리고 새 시계 기준으로 1분을 다시 센다(부분 분을 다른 시계에 섞지 않음).
- **중복:** 같은 `(device_id, boot, seq)`를 다시 보내면 서버가 `duplicate:true`를 돌려주고 펌웨어는 그 묶음을 버린다. `seq`는 재전송해도 증가하지 않는다.
- **누락:** 네트워크가 30초 넘게 끊기거나 전송이 계속 실패하면 대기 보관함이 가득 차 **가장 오래된 대기 묶음부터 버린다.** 이때 `seq`가 건너뛰어 서버에 도착하며, 펌웨어는 버린 `seq`를 지어내지 않는다. `drop(ring=...)`로 드러난다. 재부팅하면 메모리 보관함이 비워지므로 오프라인 묶음은 복구되지 않고 `boot`가 새로 뽑힌다.
- **재부팅:** `boot`가 새 난수이고 `seq`가 1부터 다시 시작하므로 이전 부팅의 묶음과 섞이지 않는다.

### 6-3. 독립 시험 서버(8014 포트)로 시험

기존 발표용 웹이 8000 포트를 쓰므로, 슬리퍼 수신·스마트폰 GPS 독립 시험 환경은 **8014 포트**를 쓴다. 실제 v3 라우트가 아직 없어도 `telescopefish-backend-v3/gps/server.py`가 `POST /api/v1/ingest/batch`를 같은 계약으로 받고, 스마트폰 위치·연결 상태·주변 시설 미리보기까지 한 화면에서 확인할 수 있다.

```bash
# Farming 루트에서: v3와 같은 DEVICE_KEYS를 환경으로 넣고 8014 기동
source v3_runtime/env.sh
.venv/bin/python telescopefish-backend-v3/gps/server.py \
  --port 8014 --allow-synthetic \
  --db telescopefish-backend-v3/gps/var/gps_test.db
```

- `--device-keys`를 생략하면 환경변수 `DEVICE_KEYS`를 사용한다(없을 때만 시험용 기본값). 따라서 v3_runtime/env.sh를 source한 셸에서 띄우면 8014와 8101 v3가 같은 `SL01-L`/`SL01-R` 키를 쓴다.
- 펌웨어는 위 3-2절 `sync_device_config.py`로 만든 `secrets.left.h`/`secrets.right.h`를 보드별로 올린다. 8101은 루프백에만 두고, v3가 8014 SQLite를 읽는 브리지(`GPS_BRIDGE_DB`)로 연결하므로 펌웨어 `SERVER_URL`은 `http://<노트북 IP>:8014/api/v1/ingest/batch` 하나만 쓴다.
- 스마트폰 시험 화면: `http://<노트북 IP>:8014/`(합성 위치 테스트) 또는 HTTPS를 켠 경우 `https://<노트북 IP>:8443/`(실제 GPS). 자세한 설정·제한은 `telescopefish-backend-v3/gps/README.md` 참고.
- 단독 목 서버만 쓸 때는 `MOCK_DEVICE_KEY=local-test-key python3 firmware/tools/mock_ingest_server.py --port 8766`(8014 시험 서버와 포트를 겹치지 않게).
- 이 시험 서버는 실제 v3 FastAPI 서버가 아니며 로컬 시험용이다. v3 연동은 8014 SQLite → 8101 v3 브리지가 담당한다.

## 7. 내부 동작 요약

### 7-1. 작업과 주기

- `measureTask` 우선순위 4, 스택 6KB: `vTaskDelayUntil`로 20ms마다 FSR 2개·MPU 1회를 읽고, 50행이 되면 묶음을 만들어 보관함에 넣는다. **측정 작업 안에서 Serial·Wi-Fi·동적 메모리 할당을 하지 않는다.**
- `uplinkTask` 우선순위 1, 스택 12KB(정상 모드만): Wi-Fi 재연결, NTP 기준점, 보관함에서 꺼내 전송·재시도. HTTP가 5초 기다려도 측정 작업이 선점해 20ms 측정을 계속한다.
- `printerTask` 우선순위 1(센서 확인 모드만): 측정 작업이 큐에 넣은 샘플을 시리얼로 출력. 큐가 가득 차면 출력만 버리고 측정은 계속하며 `dropped_out`으로 센다.

### 7-2. 센서 실패

- MPU 읽기 실패 → 그 행의 IMU 6값 `null`, FSR은 정상값. 연속 20회 실패 → `healthy=false`, 1초에 한 번 I2C 응답을 먼저 확인(`probe`)하고 응답할 때만 레지스터 초기화를 다시 한다. 버스가 죽어 있으면 긴 재시도 루프를 돌지 않아 FSR 측정 간격을 크게 밀지 않는다.
- `WHO_AM_I`가 `0x68`이 아니면 경고만 하고 레지스터 설정·검증을 계속한다(호환 칩 고려).
- **FSR 고장 감지 한계:** 이 회로는 ADC 한 점만 읽으므로 FSR 단선과 “안 누름(0 근처)”, 10kΩ 단선과 “포화(4095)”를 구분할 수 없다. FSR 값은 항상 0~4095의 유효 숫자로 보내며, 고장 진단은 별도 점검(멀티미터·저항 측정)이 필요하다.

### 7-3. 엣지 이벤트·걸음 수 (`gait.h`)

- 각 FSR에 켜짐/꺼짐 기준을 따로 둔 히스테리시스(기본 `HEEL_ON/BALL_ON 800`, `HEEL_OFF/BALL_OFF 400`).
- `heel_strike`: 둘 다 떨어진 상태가 100ms 이상 이어진 뒤, 발볼이 닿기 전에 뒤꿈치가 닿은 샘플.
- `ball_load`: `heel_strike` 뒤에 발볼이 처음 닿은 샘플. 한 걸음에 한 번.
- `toe_off`: 접지 중이었고 접지 시작 후 100ms 이상 지난 뒤 둘 다 떨어진 샘플.
- `steps`: 그 1분 동안 이 발이 **새로 접지한 횟수**. 뒤꿈치·발볼 중 먼저 닿은 쪽에서 1회. 발볼부터 닿은 걸음도 `steps`에는 넣지만 `heel_strike`/`ball_load` 이벤트는 만들지 않는다. 서서 하중만 옮기거나(두 FSR이 꺼짐 기준 아래로 내려가지 않음) 부팅 첫 샘플부터 이미 발이 닿아 있으면 새 걸음으로 세지 않는다.
- 이벤트 `t`는 그 샘플이 속한 묶음의 `t0_ms` 기준 ms다. 상태는 묶음이 바뀌어도 이어진다.

### 7-4. 1분 통계와 `no_motion`

- 1분 경계: `clock=ntp`면 epoch 분, `uptime`이면 부팅 후 60초 단위. 경계를 넘긴 첫 샘플이 속한 묶음에 직전 1분 요약을 싣는다(`start_ms = 분 인덱스×60000`).
- `still_s`: 1초 버킷마다 IMU가 모든 샘플에서 유효하고, 가속도 크기 최댓값−최솟값 `< 0.08g`(327.68 LSB)이며 자이로 세 축 절댓값이 모두 `< 10°/s`(655 LSB)일 때만 1초로 센다. IMU가 없는 초는 세지 않는다. 1분에 최대 60.
- `worn`: 그 분에 뒤꿈치 또는 발볼이 `WORN_ON(300)` 이상인 샘플이 150개(20ms×150=3초) 이상이면 `true`.
- `no_motion`: 연속 무동작 초가 120에 도달하고 최근 10초 안에 하중(`WORN_ON` 이상)이 있었으면 `{"type":"no_motion","still_s":120}`을 한 번 보낸다. 다시 움직이는 초가 나올 때까지 반복하지 않는다. 발이 바닥에서 떠 하중이 없으면 발생하지 않으며, 넘어짐 판정이 아니다.

### 7-5. 보관함·재시도·메모리

- 대기 묶음 30개(`BatchRing`) + 전송 중 1개(`inflight`, uplink 작업 로컬 복사본). 대기 보관함이 가득 차면 가장 오래된 **대기** 묶음을 버리고, 전송 중인 묶음은 덮어쓰지 않는다.
- 전송 중인 묶음은 성공·중복·동의 철회·400일 때만 비운다. 401/403·429·5xx·시간 초과·연결 실패에서는 유지하고 다시 보낸다. 재전송 시 `boot`, `seq`, `t0_ms`, 샘플 값이 처음과 같다(묶음 구조체를 그대로 다시 직렬화).
- 메모리 계산(호스트 `sizeof` 기준, 32비트 정렬):

| 항목 | 계산 | 크기 |
|---|---|---:|
| `PackedSample` | 2+12+4+1(패딩 포함) | 20B |
| `Batch` | 메타 + 50샘플 + 이벤트 24개 + minute/alert | 1,152B |
| 대기 보관함 `BatchRing` | 30 × 1,152B | 34,560B |
| 전송 중 묶음 1개 | 1 × 1,152B | 1,152B |
| JSON 버퍼 | `JSON_BUFFER_SIZE` | 8,192B |
| 작업 스택(예약) | 측정 6KB + uplink 12KB + (테스트 모드 printer 4KB) | 최대 22KB |
| 컴파일 전역 변수 | 정상 모드 링크 결과 | 83,136B (25%) |
| 남은 힙 | 정상 모드 링크 결과(런타임 동적 할당 전) | 244,544B |

- JSON 최대 크기는 50행 전부 IMU 정상일 때 약 2.1KB(테스트에서 2,122B), 8KB 버퍼를 넘지 않는다. 넘으면 잘린 JSON을 보내지 않고 그 묶음을 버리며 `json` 드롭으로 센다.

## 8. 이 환경에서 확인한 것 (2026-12-19 KST)

### 8-1. 컴파일

- 도구: `arduino-cli 1.6.1`, 코어 `esp32:esp32@3.3.12`.
- 2026-12-19 05시대: `sync_device_config.py`로 만든 양발 로컬 설정(`secrets.left.h`/`secrets.right.h`, 키 값은 출력하지 않음)으로 왼발·오른발 각각 정상·센서 확인 모드를 컴파일했다.

| 모드 | 결과 |
|---|---|
| 왼발 정상 (`SENSOR_TEST 0`) | 성공, 경고 0. 프로그램 1,150,553B(87%), 전역 변수 83,136B(25%), 남은 힙 244,544B |
| 왼발 센서 확인 (`SENSOR_TEST 1`) | 성공, 경고 0. 프로그램 337,822B(25%), 전역 변수 15,424B(4%), 남은 힙 312,256B |
| 오른발 정상 (`SENSOR_TEST 0`) | 성공, 경고 0. 프로그램 1,150,553B(87%), 전역 변수 83,136B(25%), 남은 힙 244,544B |
| 오른발 센서 확인 (`SENSOR_TEST 1`) | 성공, 경고 0. 프로그램 337,822B(25%), 전역 변수 15,424B(4%), 남은 힙 312,256B |
| `secrets.h` 없음 | 의도한 `#error`로 실패(위 3-3절 메시지, 기존 확인) |

- 현재 시점 실제 USB 시리얼 보드는 연결되어 있지 않아 업로드·실기기 수신은 하지 못했다.

### 8-2. PC 순수 C++ 시험 (`g++ -std=c++17 -Wall -Wextra -Werror`)

```text
firmware/tests/test_gait.cpp   9개 시험, 234 checks, 0 failures
  PASS test_1_60_steps: events=180 minutes=1
  PASS test_step_across_batch_boundary: batches=61 minute_batches=1
  PASS test_threshold_noise: steps=1 heel_strike=1 ball_load=1 toe_off=0
  PASS test_ball_first_step: steps=1 heel_strike=0 ball_load=0 toe_off=1
  PASS test_standing_weight_shift: events=0 steps=0
  PASS test_no_motion_while_loaded: alerts=1 (t=120000 still_s=120)
  PASS test_no_motion_without_load: alerts=0 worn=false
  PASS test_imu_missing_not_still: still_s=55 (expected 55)
  PASS test_clock_switch: minutes=1
firmware/tests/test_batch.cpp  6개 시험, 126 checks, 0 failures
  PASS test_spec_example_json: bytes=402
  PASS test_uptime_alert_and_64bit: bytes=239
  PASS test_overflow_never_truncates: 50-row bytes=2122
  PASS test_json_escaping
  PASS test_ring_capacity_and_drop: capacity=30, dropped_oldest_on_31st
  PASS test_response_classification
```

실행 명령:

```bash
g++ -std=c++17 -Wall -Wextra -o /tmp/test_gait  firmware/tests/test_gait.cpp  && /tmp/test_gait
g++ -std=c++17 -Wall -Wextra -o /tmp/test_batch firmware/tests/test_batch.cpp && /tmp/test_batch
```

- `test_spec_example_json`은 `docs/api-db-spec.md`의 예시 JSON과 같은 값(2행·이벤트 3개·minute 객체)을 넣어 만든 JSON 문자열이 명세 예시와 필드 순서·값까지 같은지 비교한다.
- 64비트 `t0_ms=9007199254740993`(2^53+1), `boot=4294967295`가 정밀도 손실 없이 그대로 나오는지 확인한다.

### 8-3. 로컬 목 서버 시험

`mock_ingest_server.py`를 127.0.0.1:8766에 띄우고 같은 keep-alive 연결에서 순서대로 확인했다.

| 요청 | 결과 |
|---|---|
| 틀린 `X-Device-Key` | HTTP 401 `{"error":{"code":"UNAUTHORIZED",...}}` |
| 올바른 키 + 명세 예시 묶음 | HTTP 200 `{"stored": true, "seq": 1834, "duplicate": false, "server_ms": ...}` |
| 같은 묶음 재전송 | HTTP 200 `duplicate: true` |
| 필드 누락 본문 | HTTP 400 `VALIDATION` |
| 400 뒤 같은 연결로 정상 묶음 재전송 | HTTP 200 `duplicate: true` (연결 유지) |

### 8-4. 확인하지 못한 것

- 실제 ESP32-C3 보드 업로드·부팅, USB CDC 시리얼, MPU-6050/FSR 실측, 50Hz 간격(최대 25ms 이내), Wi-Fi 핫스팟·NTP·HTTPS, 1시간 배터리, 두 보드 동시 수신, 실제 v3 FastAPI 서버 연동은 **미검증**이다.

## 9. 실제 보드에서 확인할 체크리스트

- [ ] Arduino IDE/arduino-cli에서 `ESP32C3 Dev Module`, `USB CDC On Boot: Enabled`로 업로드되고 시리얼이 보인다.
- [ ] `SENSOR_TEST=1`: 평평하게 둘 때 가속도 크기 약 4096, 뒤꿈치를 누르면 `fsr_heel`만, 발볼을 누르면 `fsr_ball`만 오른다.
- [ ] `SENSOR_TEST=1`: MPU 선을 빼면 IMU 6칸이 빈칸이고 FSR은 계속 나오며, 다시 꽂으면 1초 단위 재초기화로 살아난다.
- [ ] `SENSOR_TEST=1`: CSV로 기준값을 정하고 `config.h`의 임시 기준값을 실제 센서에 맞게 고친다.
- [ ] `SENSOR_TEST=0`: 1분 동안 서버(목 서버)에 들어온 묶음이 58~60개다.
- [ ] 핫스팟을 20초 껐다 켜면 빠진 `seq`가 순서대로 들어오고, 그동안 `max_dt_ms`가 25ms를 넘지 않는다.
- [ ] 401(키 오류)에서 5초 간격 재시도하고, 키를 고친 뒤 정상 묶음부터 이어서 들어간다.
- [ ] 왼발·오른발 두 보드를 동시에 켜도 `device_id`·`side`가 섞이지 않는다.
- [ ] 20걸음을 걸으면 한 발의 걸음 수가 10±1이고, `heel_strike`·`ball_load`·`toe_off` 순서가 맞다.
- [ ] 앉아서 2분 이상 가만히 있으면 `no_motion`이 한 번 오고, 다시 움직이면 멈춘다.
- [ ] 보조배터리로 1시간 동안 꺼지지 않는다.

## 10. 알려진 한계와 주의

1. **실제 보드·실서버 미검증:** 0절·8-4절 참조. 특히 배포 v3 서버에 `/api/v1/ingest/batch`가 생기면 같은 `DEVICE_KEY`·기기 등록·동의 상태를 서버 쪽에서 준비해야 한다.
2. **NTP 기준점은 부팅 후 한 번만:** 장시간 운행 시 보드 시계 드리프트가 누적될 수 있다. 재동기화가 필요하면 재부팅하거나 기준점 재조정 로직을 추가해야 한다(현재는 묶음 간 시각 역행 방지를 우선).
3. **시계 모드 전환 시 부분 분 손실:** `uptime`으로 보내다 NTP가 잡히면 그때까지 집계한 부분 분은 보내지 않고 새 시계에서 1분을 다시 센다. 서버에 1분 통계가 한 주기 늦거나 빠질 수 있다.
4. **보관함은 RAM만:** 재부팅하면 최근 30개 묶음도 사라진다. 오프라인 30초 초과 시 오래된 대기 묶음이 `seq` 건너뜀으로 남는다.
5. **FSR 고장 감지 불가:** 2-wire 분압 ADC로는 단선·포화·무부하를 구분하지 못한다.
6. **임시 기준값:** `HEEL_ON/OFF`, `BALL_ON/OFF`, `WORN_ON`, `STILL_*`, `NO_MOTION_S`는 측정 전 임시값이다. 실측 CSV로 조정하기 전의 이벤트·걸음 수를 현장 성능으로 해석하지 않는다.
7. **`ROOT_CA` 빈 값:** https에서 인증서 검증을 끈다. 배포에서는 반드시 채운다.
8. **`SENSOR_TEST` 기본값:** 최종 통합 펌웨어는 현장 전송을 위해 0이다. P01 단계 기본값 1과 다르다. 센서 점검 시 1로 바꾼다.
9. **`no_motion`의 한계:** 발이 바닥에 닿아 하중이 있는 정지에만 발생한다. 발이 뜬 넘어짐은 서버의 자세 이상(`posture`) 판단 영역이며 펌웨어는 넘어짐 판정을 하지 않는다.
10. **범위 제외:** BLE, OTA, 배터리 잔량, 걸음 수의 서버 재계산, 실시간 스트리밍(1초 묶음 단위 전송), HTTPS 인증서 자동 갱신은 구현하지 않았다.
