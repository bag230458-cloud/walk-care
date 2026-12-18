# 스마트폰 GPS + 양발 슬리퍼 독립 수신 시험 환경 (포트 8014)

기존 발표용 웹(`127.0.0.1:8000`), `telescopefish-backend-v3/server`, AI 학습 모델을 수정하지 않고, 스마트폰 위치와 양발 슬리퍼 센서를 한 화면에서 검증하는 독립 시험 환경이다. 표준 라이브러리만 사용하며 외부 지도·LLM·공공 API를 호출하지 않는다.

- **HTTP 8014**: ESP32-C3 슬리퍼 수신(`POST /api/v1/ingest/batch`) + 시험 화면
- **HTTPS 8443(선택)**: 스마트폰 실제 GPS용. HTTP 8014와 같은 SQLite를 공유한다.
- 위치 좌표는 시험 서버 SQLite에만 저장하고 상태 응답·로그·추천 문맥에 개인 좌표를 다시 내보내지 않는다.

## 1. 구성 파일

| 파일 | 역할 |
|---|---|
| `server.py` | 독립 HTTP/HTTPS 시험 서버, SQLite 저장, 동의·수집·위치·연결·주변 시설 API |
| `web/index.html`, `styles.css`, `app.js`, `favicon.svg` | 스마트폰용 위치 전송·수신 상태 시험 화면(외부 CDN 없음) |
| `tests/test_gps_server.py` | HTTP 계약·동의·정확도·오래된 위치·철회·연결·로그 프라이버시·합성 위치 추천 제외·HTTP 실제 위치 거부·환경변수 `DEVICE_KEYS` 사용 시험 11개 |
| `tests/test_export_session_csv.py` | 합성 배치로 좌우 CSV·단위·결측·포화·단계별 메타를 시험 |
| `tools/sync_device_config.py` | 현재 LAN IP·`v3_runtime/env.sh`의 `DEVICE_KEYS`로 양발 `secrets.left.h`/`secrets.right.h`/`secrets.h` 생성(비밀값 비출력, 600) |
| `tools/v3_location_bridge.py` | 8014 SQLite의 실제 `phone` 위치만 8101 v3 위치 API로 미러링(합성 제외, 동의 철회 전파) |
| `tests/test_v3_location_bridge.py` | 가짜 v3로 위치 브리지의 합성 제외·중복 방지·동의 철회·401 재로그인 시험 |
| `EMERGENCY_LOCATION_CONTRACT.md` | 긴급 도움 요청 시 위치 1회 확인 조건·실패 시 SOS 독립성·수용 시험표 |
| `tools/export_session_csv.py`, `tools/observer_record_template.csv` | 8014 DB에서 좌우 CSV·세션 메타 내보내기, 관찰자 기록 양식 |
| `tests/test_firmware_reconnect.cpp` | 펌웨어 묶음 생성·30개 보관·20초 단절 후 순서 재전송 논리 합성 시험 |
| `tests/e2e_gps_web.py` | Chromium 모바일 390×844 + Geolocation 모의 E2E (실제 위치 전송, 중단·재개·철회, 정확도 저하, HTTP 합성) |
| `tests/e2e_gps_webkit.py` | iPhone 13 크기 WebKit(Safari 엔진) + Geolocation 모의 E2E. WebKit 마이크로초 timestamp 정규화 확인 |
| `verification/` | E2E 스크린샷(`e2e_mobile_connected.png`, `e2e_http_synthetic.png`, `e2e_webkit_iphone_connected.png`) |

## 2. 실행

### 2-1. 시험 서버 (Farming 루트에서)

```bash
# HTTP 8014: 슬리퍼 수신 + 시험 화면. --allow-synthetic는 로컬 시험용 합성 위치 버튼을 켠다.
python3 telescopefish-backend-v3/gps/server.py --port 8014 --allow-synthetic

# 실제 스마트폰 GPS까지 같은 서버에서: HTTP 8014(슬리퍼) + HTTPS 8443(폰)
python3 telescopefish-backend-v3/gps/server.py \
  --port 8014 --allow-synthetic \
  --https-port 8443 --tls-cert /path/to/server-cert.pem --tls-key /path/to/server-key.pem
```

- 기본값: 대상자 `9` ↔ 기기 접두어 `SL01`(`SL01-L`, `SL01-R`). 기기 키는 `--device-keys` → 환경변수 `DEVICE_KEYS` → 그래도 없을 때만 시험용 기본값 순으로 정한다. 현재 8014는 `v3_runtime/env.sh`를 source해 8101 v3와 같은 키로 기동한다. 기존 발표용 서버 8000 포트는 건드리지 않는다.
- 주요 옵션: `--device-keys`, `--pairings "SL01:9"`, `--elder-dongs "9:명동"`(동 중심 폴백), `--max-accuracy-m 100`, `--location-live-fresh-s 30`, `--sensor-fresh-s 5`, `--location-ttl-s 900`, `--allow-synthetic`.
- **실제 위치(`source:"phone"`)는 HTTPS 연결에서만 받는다.** 기본 HTTP 8014에 `source:"phone"`을 보내면 403 `SECURE_REQUIRED`다. 로컬 자동화 시험에서만 `--allow-insecure-phone-location`을 명시해 HTTP도 허용한다(현재 8014 실행 서버에는 이 플래그를 쓰지 않음).
- `--allow-synthetic`를 빼면 `source:"synthetic"` 위치는 403으로 거절되고 화면의 합성 버튼도 숨겨진다.
- 시험용 DB: `gps/var/gps_test.db`(SQLite, 위치 좌표 포함). 실제 개인 위치가 들어가면 시험 후 삭제한다.
- 서버 로그에는 메서드·경로(쿼리 제외)·HTTP 코드만 남기고 본문·좌표·기기 키는 남기지 않는다.

### 2-2. 슬리퍼 펌웨어 설정 (양발)

펌웨어 `SERVER_URL`·`DEVICE_ID`·`SIDE`·`DEVICE_KEY`는 양발 설정 파일을 자동으로 맞춘다. **Farming 루트에서:**

```bash
source v3_runtime/env.sh
.venv/bin/python telescopefish-backend-v3/gps/tools/sync_device_config.py --ip "$(ipconfig getifaddr en0)" --port 8014
```

- 생성 파일(모두 gitignore 대상, 권한 600): `firmware/slipper/secrets.left.h`(`SL01-L`, `'L'`), `secrets.right.h`(`SL01-R`, `'R'`), `secrets.h`(왼발 기본). `SERVER_URL`은 `http://<노트북 IP>:8014/api/v1/ingest/batch`, `DEVICE_KEY`는 `v3_runtime/env.sh`의 `DEVICE_KEYS`와 같은 값이다. 스크립트는 키·비밀번호를 출력하지 않고 일치 여부(`key_matches_env`, `url_ok`, `mode_600`)만 보여준다.
- **왼발 업로드:** `cp firmware/slipper/secrets.left.h firmware/slipper/secrets.h`. **오른발 업로드:** `cp firmware/slipper/secrets.right.h firmware/slipper/secrets.h`. 업로드 후 `secrets.h`는 왼발로 되돌린다.
- 핫스팟이 바뀌어 노트북 IP가 달라지면 위 동기화 명령을 다시 실행한다.
- 두 보드 모두 같은 2.4GHz 핫스팟(예: 아이폰은 **최대 호환성** 켜기, 안드로이드는 2.4GHz 대역)에 연결한다.
- 펌웨어는 50Hz 측정·1초(50행) 묶음·최근 30개 대기 보관·1/2/4/8초 backoff·401/403 5초 재시도·Wi-Fi 5초 재연결을 그대로 유지한다. 양발 정상·센서 확인 모드 컴파일은 경고 0으로 통과했고, 실제 보드 업로드·수신은 보드 미연결로 아직 하지 않았다.
- `firmware/slipper/secrets*.h`는 git·압축 배포본에 넣지 않는다.

### 2-3. 네트워크 준비

1. 스마트폰 핫스팟을 켜고 노트북과 ESP32 두 보드를 같은 핫스팟에 연결한다.
2. 노트북 IP 확인: macOS `ipconfig getifaddr en0` (예: `172.20.10.5`). 그 IP를 펌웨어 `SERVER_URL`과 아래 폰 접속 주소에 쓴다.
3. 노트북 방화벽에서 8014(HTTP)·8443(HTTPS) 인바운드 허용.
4. 핫스팟의 **클라이언트 격리(AP isolation)** 가 켜져 있으면 ESP32·폰이 노트북에 접속하지 못한다. 아이폰 핫스팟은 대체로 허용되지만, 안드로이드 제조사·설정에 따라 다르므로 ESP32가 서버에 닿지 않으면 이 설정을 먼저 확인한다.
5. 서버 상태 확인: `curl http://127.0.0.1:8014/api/v1/health`

## 3. 스마트폰 접속·설정 (아이폰/안드로이드)

### 3-1. 주소와 HTTPS가 필요한 이유

브라우저 Geolocation API는 **보안 컨텍스트(HTTPS 또는 localhost)** 에서만 동작한다. 폰에서 `http://<노트북 IP>:8014/`로 열면 페이지·수신 상태·합성 위치 시험은 되지만 **실제 GPS 권한 요청은 브라우저가 막는다.** 페이지는 이 경우 경고를 띄우고 실제 GPS 시작 버튼을 비활성화한다.

실제 위치 전송은 HTTPS 8443으로 접속한다: `https://<노트북 IP>:8443/`.

- **신뢰된 인증서가 필요하다.** 자체 서명 인증서를 폰이 신뢰하지 않으면 Safari/Chrome이 위치 권한을 주지 않거나 경고 화면을 띄운다. 노트북에서 `mkcert`로 로컬 CA와 `<노트북 IP>`용 인증서를 만든 뒤, 그 루트 CA를 폰에 설치·신뢰하는 방법을 권장한다.
  ```bash
  # 예: mkcert 설치 후 (도구 설치·폰 프로필 설치는 팀이 직접)
  mkcert -install
  mkcert -cert-file server-cert.pem -key-file server-key.pem 172.20.10.5 192.168.0.10 localhost 127.0.0.1
  ```
  인증서에 실제 노트북 핫스팟 IP를 SAN으로 넣어야 한다.
- **아이폰(Safari)**: 루트 CA 파일을 AirDrop/메일로 받아 **설정 → 일반 → VPN 및 기기 관리**에서 프로필 설치 → **설정 → 일반 → 정보 → 인증서 신뢰 설정**에서 해당 루트 CA 전체 신뢰 켜기. Safari에서 `https://<노트북 IP>:8443/` 접속 → 주소창 메뉴/사이트 설정에서 위치 **허용**. 위치 권한 팝업은 페이지의 ‘동의하고 위치 전송 시작’을 눌러야 뜬다.
- **안드로이드(Chrome)**: 루트 CA를 다운로드해 **설정 → 보안/암호화 및 사용자 인증 정보 → 인증서 설치 → CA 인증서**로 설치(제조사 메뉴 이름은 다를 수 있음. Chrome이 사용자 CA를 신뢰하지 않는 버전이면 신뢰된 공인 인증서나 조직 CA가 필요). `https://<노트북 IP>:8443/` 접속 → 사이트 정보 → 권한 → 위치 **허용**.
- HTTPS를 구성할 수 없을 때 **합성 위치(테스트 전용)** 로 통신·연결만 시험할 수 있다. 실제 개인 위치를 평문 HTTP 터널·외부 프록시로 보내지 않는다.
- 실제 아이폰·안드로이드 실기기에서의 위 절차는 이 환경에서 실행하지 못했다(7절).

### 3-2. 화면 사용 순서

1. `대상자 번호`(기본 9) 확인. 연결 기기 `SL01-L`, `SL01-R`가 표시된다.
2. **위치 정보 제공에 동의합니다** 체크 → ‘동의하고 위치 전송 시작’ 클릭. 이때 처음으로 브라우저 위치 권한 팝업이 뜬다. 체크만으로는 수집하지 않는다.
3. 권한을 허용하면 현재 위치가 서버로 전송되고 화면에 정확도·마지막 측정/전송 시각·위치 나이·연결 상태가 갱신된다.
4. 양발 슬리퍼가 1초 묶음을 보내면 왼발·오른발 카드가 ‘정상’, 연결 배지가 ‘연결됨’으로 바뀐다. 위치–왼발/오른발 시각차, NTP/수신 시각(근사) 기준, 50Hz·1초 묶음 확인, 중복 수신 수를 보여 준다.
5. ‘전송 중단’은 위치 감시만 멈추고 동의는 유지한다. ‘동의 철회·삭제’는 동의를 철회하고 서버에 저장된 위치 스냅샷을 즉시 삭제한다.
6. ‘위치 기반 주변 시설 미리보기’는 동의한 최신 위치가 유효하면 그 위치 기준, 없으면 `--elder-dongs`로 준비한 동 중심 기준, 둘 다 없으면 ‘위치 기준 없음’으로 표시한다.

### 3-3. 권한 거부·정확도 저하·오래된 위치·화면 잠금

| 상황 | 화면·서버 동작 |
|---|---|
| 위치 권한 거부 | 브라우저 오류 코드 1을 받으면 위치 감시를 멈추고 서버 수집 상태를 비활성화한다. 동의 기록은 남지만 위치는 수집하지 않으며, OS/브라우저 설정에서 허용한 뒤 다시 시작해야 한다 |
| 위치 확인 불가/시간 초과 | 감시는 유지하고 “측위 불가/시간 초과” 안내만 표시한다. 다음 위치 갱신을 기다린다 |
| 위치 정확도 저하 | 페이지가 `accuracy > max_accuracy_m`(기본 100m)이면 전송하지 않고 “정확도 낮음”을 표시한다. 서버도 같은 기준으로 422 `ACCURACY_TOO_LOW`를 돌려주며 저장하지 않는다 |
| 합성 위치 | `source:"synthetic"`은 `--allow-synthetic` 시험 서버에서만 허용. 화면·연결 상태에는 `합성 위치(테스트)`로 표시하고, 주변 시설 미리보기도 `synthetic_test`로 라벨링하며 실제 추천 문맥에서는 제외한다 |
| 오래된 위치 | 실시간 신선도(`location_live_fresh_s`, 기본 30초)를 넘으면 위치 나이를 ‘오래됨’으로 표시하고 연결을 해제한다. TTL(`location_ttl_s`, 기본 900초)을 넘으면 추천 기준에서도 제외한다 |
| 오래된 측정값 업로드 | 측정 시각이 `max_fix_age_s`(기본 120초)보다 오래되거나 30초 이상 미래면 서버가 400 `STALE_LOCATION_FIX`/`FUTURE_FIX`로 거부한다 |
| 화면 잠금·백그라운드 | 브라우저가 위치 갱신을 멈출 수 있다. 서버는 위치가 오래되면 자동으로 ‘위치 오래됨’으로 바꾼다. 화면으로 돌아오면 `visibilitychange`에서 위치 감시를 다시 시작해 새 위치를 요청한다. **백그라운드 추적·서비스 워커 위치 수집은 하지 않는다** |
| 핫스팟 연결 해제 | 펌웨어는 측정을 멈추지 않고 최근 묶음을 RAM에 보관하다가 Wi-Fi가 돌아오면 오래된 것부터 재전송한다. 서버 연결이 5초(`sensor_fresh_s`) 넘게 없으면 해당 발을 ‘지연→끊김’으로 표시하고 ‘연결됨’을 해제한다 |
| 동의 철회 | 새 위치 수신 거부, `locations` 행 즉시 삭제, 주변 시설 기준 ‘없음’, 화면 로컬 표시 초기화 |

## 4. 서버 API (독립 시험 환경)

모든 오류는 `{"error":{"code","message","detail"}}` 형식이다. 시험 환경에는 사용자 로그인이 없으며, 같은 네트워크의 시험용으로만 쓴다.

| 메서드·경로 | 역할 |
|---|---|
| `POST /api/v1/ingest/batch` | v3 수신 계약. 헤더 `X-Device-Key`. `SL01-L`/`SL01-R`을 각각 `SIDE`와 대조하고 접두어 `SL01`을 대상자 9로 연결. `(device_id, boot, seq)` 중복은 `duplicate:true` |
| `GET /api/v1/gps/config` | 기본 대상자, 연결 기기, 정확도·신선도 기준, 합성 허용 여부. 기기 키는 반환하지 않음 |
| `PUT /api/v1/elders/{id}/consent` | `{scope:"location", granted:true|false}`. `false`면 저장 위치를 즉시 삭제하고 수집 중단 |
| `POST /api/v1/elders/{id}/location/collection` | `{active:true|false}`. `true`는 위치 동의가 있어야 가능. `false`는 동의를 유지한 채 수집만 중단 |
| `POST /api/v1/elders/{id}/location` | `{lat,lng,accuracy_m,captured_at,source?}`. 동의·수집 활성·정확도·측정 시각 신선도를 서버가 확인. 응답에 좌표 없음. `source`는 `phone` 또는 `synthetic`(서버 `--allow-synthetic`일 때만) |
| `GET /api/v1/gps/status?elder_id=9` | 동의·수집·위치 메타(나이·정확도·신선도, **좌표 없음**)·양발 센서 상태·시각차·연결 상태 |
| `GET /api/v1/places/nearby?elder_id=9&radius_m=1500` | 테스트 미리보기. 공개 샘플 무료급식소를 반경 내 직선거리순으로 반환. 실제 위치면 `consented_location`, 합성 위치면 `synthetic_test`(테스트 전용, `test_only:true`)로 명시하고, 개인 좌표는 반환하지 않음 |
| `GET /api/v1/gps/recommendation-context?elder_id=9` | 향후 이상 징후 자동 추천용 문맥. 실제 `phone` 위치만 사용하며 **합성 위치는 절대 사용하지 않는다**(합성만 있으면 `location_basis:"none"`, `location_ready:false`, `synthetic_location_excluded:true`). 상위 3개 시설의 이름·주소·거리(좌표 없음)·센서 준비 여부만 반환 |

### 4-1. 같은 사용자 연결과 시각차

- 연결(`linked`)은 **위치 동의 + 수집 활성 + 위치가 실시간 신선도 이내 + 왼발·오른발 모두 `sensor_fresh_s` 이내 수신**일 때다. 하나라도 빠지면 `no_consent`·`paused`·`sensors_waiting`·`location_stale`·`no_sensors`로 이유를 구분한다.
- 시각차 = 위치 측정 시각 − 슬리퍼 마지막 샘플 시각. `clock:"ntp"`이고 `t0_ms`가 현재보다 10초 이상 미래가 아니면 `t0_ms + 마지막 t`를 측정 시각으로 쓴다. `clock:"uptime"`이거나 시계가 잘못됐으면 서버 수신 시각을 근사값으로 쓰고 `time_basis:"receive_time_est"`로 표시한다.
- 수신 지연(`receive_latency_ms`)은 NTP 묶음에서만 계산한다. uptime 묶음은 서버가 수신 시각으로 보정하므로 지연을 별도로 단정하지 않는다.
- `POST /ingest/batch`는 보드가 보낸 `seq`를 그대로 저장하고, 중복은 저장하지 않고 `duplicate:true`만 돌려준다. 통신 단절로 `seq`가 비면 서버는 빠진 번호를 지어내지 않는다.

## 5. RAG 위치 연동 설계와의 관계

참고 문서: `server/app/rag/LOCATION_AUTOTRIGGER.md`(다른 세션이 작성한 설계, 수정하지 않음).

| 설계 문서 항목 | 이 독립 시험 환경 | 실제 v3 백엔드에 남은 일 |
|---|---|---|
| 위치 동의를 최신 이력으로 판정, 철회 시 스냅샷 삭제 | 시험용 SQLite `consents`·`locations`로 구현 | `004_location_consent.sql`로 `consents.scope='location'`·`elder_locations` 추가 필요 |
| 명시적 버튼 후에만 권한 요청, 자동 수집 금지 | 체크 후 ‘전송 시작’ 클릭 때만 `watchPosition` | 기존 앱 동의 화면·API에 `scope:"location"` 연결 필요 |
| 정확도 한도·TTL·오래된 위치 시 폴백 | 100m·30초 신선도·900초 TTL, 실패 시 `dong_center`/`none` | 동일 기준을 v3 `places/nearby`에 적용하고 `location_basis` 필드 합의 필요 |
| 개인 위치를 지도·목록·LLM·RAG·로그에 넣지 않음 | 상태·로그·추천 문맥에서 좌표 제거, 시설 거리만 서버 계산 | v3 `agent_ask`·`places/nearby`·접근 로그에 같은 제한 적용 필요 |
| 시설 거리 계산은 서버 내부에서 | `data/place-samples.json`의 공개 무료급식소 13곳으로 하버사인 계산(최대 5km, 기본 1.5km) | 실제 v3 공공데이터 캐시(`places`)와 연결 |
| 이상 징후 때만 자동 추천 | `GET /api/v1/gps/recommendation-context`가 좌표 없는 문맥·상위 3곳 반환 | B05/B03의 `care_scores.trend`·`gait_changed`·`no_motion`·`posture` 확정 이벤트와 `agent_ask` 연결 |

- 이 시험 환경은 LLM·RAG 검색·케이스 자동 생성을 하지 않는다. 추천 문맥은 이상 징후가 났을 때 v3가 호출할 입력 형태를 미리 고정한 것이다.
- 개인 좌표는 외부 생성형 AI·RAG 질의·검색어·로그·상태 응답에 들어가지 않는다. 주변 시설 미리보기·문맥에는 **시설의 공개 정보와 거리**만 들어간다.

## 6. 검증 결과 (2026-12-19 KST, 이 환경에서 실제 실행)

| 구분 | 결과 | 성격 |
|---|---|---|
| 서버 HTTP 계약 시험 `tests/test_gps_server.py` | **11 tests OK** — 인증 401, 400 검증, 중복 `duplicate:true`, side 불일치 400, 동의 전 403, 수집 중단 409, 정확도 250m 422, 오래된 측정 400, 철회 후 위치 삭제, keep-alive 401→200, uptime 기준, 위치 없음/만료, 합성 비활성 403, HTTP `source:phone` 403 `SECURE_REQUIRED`, 합성 위치 `synthetic_test`·추천 문맥 제외, 로그에 개인 좌표·기기 키 없음, 환경변수 `DEVICE_KEYS` 사용(플래그 생략) | 모의(로컬 HTTP, 합성 센서·합성 위치) |
| 8014 인증·양발 설정 정합 확인 | `sync_device_config.py`: 왼발/오른발/base 모두 `key_matches_env=true`, `url_ok=true`, `mode_600=true`; 별도 임시 포트·임시 SQLite에서 실제 생성 헤더로 합성 50행 배치 전송: 왼발·오른발 200 `stored:true`, 같은 배치 `duplicate:true`, 틀린 키 401, side 불일치 400, 상태 `L/R ok`·`rate_ok:true`·`sample_count:50`. 서버 로그에 키 없음. | 합성(임시 DB, 실제 v3/실측 DB 미변경) |
| 펌웨어 양발 컴파일 | 왼발/오른발 × 정상/`SENSOR_TEST=1` 모두 성공, 경고 0. 정상 1,150,553B·전역 83,136B, 센서 확인 337,822B·전역 15,424B | 컴파일만(실제 보드 없음) |
| CSV 내보내기 시험 `tests/test_export_session_csv.py` | **1 test OK** — 합성 50행, IMU 결측 1행, 4095 포화율 100%, no_load 단계 `ball_always_max=true`, 빈 오른발 CSV | 합성(실측 아님) |
| v3 위치 브리지 시험 `tests/test_v3_location_bridge.py` | **2 tests OK** — 합성 위치·합성 동의는 v3 호출 0, 실제 phone 위치만 동의 true+1회 전송, 중복 폴링 무전송, 동의 철회 시 v3 false, 401 재로그인. 로그·상태 파일에 좌표·비밀번호·토큰 없음 | 가짜 v3 HTTP(실제 v3/DB 아님) |
| 펌웨어 재연결 논리 `tests/test_firmware_reconnect.cpp` | **409 checks, 0 failures** — 50Hz 45초 중 20초 오프라인 동안 20묶음 보관 후 seq 1..45 순서 재전송, 35초 오프라인 시 30개 초과분 가장 오래된 5개 폐기(seq 6..35 유지), 중복 응답 종료 처리 | 합성(실제 ESP32/핫스팟 아님) |
| Chromium 모바일 E2E `tests/e2e_gps_web.py` | **58 checks, 0 failures** — 390×844, Geolocation 모의: 동의 전 비활성→동의·시작→첫 전송→양발 50Hz 연결→시각차·주변 시설→중단→재개→철회·삭제→정확도 250m 보류→LAN HTTP 합성 위치 연결(`합성 위치(테스트)`, 미리보기 테스트 전용, 추천 문맥 제외). 페이지 예외 0·콘솔 오류 0·가로 넘침 없음 | 모의 브라우저(Android Chrome 계열 엔진의 모바일 크기) |
| WebKit iPhone 13 크기 E2E `tests/e2e_gps_webkit.py` | **17 checks, 0 failures** — Safari 엔진에서 동의·GPS 모의 전송·WebKit 마이크로초 timestamp→ms 정규화·양발 연결·주변 시설·철회·위치 삭제. 앱 동작 중 콘솔 오류 0 | 모의 브라우저(Safari 엔진, 실제 아이폰 아님) |
| HTTP 8014 + HTTPS 8443 동시 기동 | 두 포트 모두 `/api/v1/health` 200, HTTPS에서 저장한 동의를 HTTP에서 조회됨(같은 SQLite 공유) | 로컬 자체 서명 인증서 시험 |
| 펌웨어 50Hz·1초 묶음·재연결 코드 | 기존 펌웨어 컴파일 성공(경고 0), `firmware/tests` 234+126 checks 통과, 이번 재연결 시험 409 checks 통과 | 컴파일·호스트 시험. **실제 보드·핫스팟 아님** |

### 6-1. 실제 장비에서 검증하지 못한 항목

- **실제 아이폰·안드로이드**: Safari/Chrome 실기기에서 HTTPS 신뢰 인증서 설치, 위치 권한 팝업, 화면 잠금/백그라운드 시 위치 갱신 중단·복귀, 실제 GPS 정확도 변화는 검증하지 못했다.
- **실제 스마트폰 핫스팟**: ESP32-C3 두 보드와 노트북을 실제 핫스팟에 동시 연결한 50Hz·1초 전송, AP 격리·방화벽, 20초 핫스팟 차단 후 자동 재연결은 보드가 없어 검증하지 못했다.
- **실제 v3 백엔드**: `server/`의 `/api/v1/ingest/batch`·`location`·`places/nearby` 라우트와 PostgreSQL·동의·기기 등록 연동은 이 독립 시험 환경에서 수행하지 않았다. B01-B까지의 인증 서버와 위 수신·위치 라우트의 실제 통합은 서버 세션에서 추가 확인이 필요하다.
- **실제 공공데이터 API·LLM·RAG**: 주변 시설은 `data/place-samples.json` 샘플이며, LLM/RAG/케이스 자동 생성은 호출하지 않았다.
- **실제 위치 개인정보 영향평가·운영 배포**: 이 환경은 로컬 시험용이며 인증·접근통제·감사로그·HTTPS 운영 설정을 대신하지 않는다.

## 6-2. 8014 시험 환경 ↔ 8101 v3 백엔드 연결

```
ESP32-C3 (SL01-L, SL01-R) ──HTTP LAN:8014──▶ gps/server.py (8014, SQLite gps_test.db)
                                                   │  ├─ 시험 화면: 수신 상태·최신 seq·50Hz 확인
                                                   │  └─ v3 ingest bridge (8101 내부 job, 1초):
                                                   │       새 batches → v3 receive_batch() → gait_batches / elders/9/live
스마트폰 실제 GPS ──HTTPS LAN:8443──▶ gps/server.py ─▶ locations(source=phone)
                                                   └─ v3_location_bridge.py (로컬, 1초):
                                                         실제 phone만 → 8101 PUT location-consent / POST location
```

- **센서 경로:** v3 `server/app/ingest/bridge.py`가 이미 8014 SQLite(`GPS_BRIDGE_DB`, `v3_runtime/env.sh`에 우리 `gps/var/gps_test.db`로 설정)를 1초마다 읽어 v3 정상 수신 경로로 미러링한다. 8101은 `127.0.0.1` 루프백에만 있어도 되고, ESP32는 같은 핫스팟의 노트북 LAN IP:8014로만 보낸다.
- **위치 경로:** 실제 `source="phone"` 위치만 `tools/v3_location_bridge.py`가 8101 `PUT /api/v1/elders/9/location-consent`·`POST /api/v1/elders/9/location`으로 미러링한다. 합성 위치(`synthetic`)와 합성 전용 동의는 v3로 보내지 않는다. 8014에서 동의를 철회하면 브리지가 켜 둔 v3 동의도 false로 내려 v3 저장 위치를 삭제한다. 위치 브리지는 `v3_runtime/env.sh`의 `DEMO_PASSWORD`를 환경으로만 읽고 로그·상태 파일에 비밀번호·토큰·좌표를 남기지 않는다.
- **현재 실행 상태(2026-12-19 05시대):** 8014 시험 서버(`*:8014`)와 위치 브리지가 실행 중이고, 8101 v3·8100 웹·8000 발표 서버·8020 리허설 서버는 다른 세션이 관리하므로 재기동·수정하지 않았다. 8101 `/api/v1/ingest/batch`는 활성(빈 본문 400)이며, 읽기 전용 확인 결과 v3 `devices`는 `SL01-L`/`SL01-R`(둘 다 elder 9), `gait_batches`·`ingest_receipts`·`elder_locations`는 0건이다.
- **LAN 주소·인증:** 2026-12-19 05시대 기준 노트북 LAN IP는 `10.40.8.169`다. `sync_device_config.py`로 `secrets.left.h`/`secrets.right.h`/`secrets.h`의 `SERVER_URL`을 `http://10.40.8.169:8014/api/v1/ingest/batch`로, `DEVICE_KEY`를 `v3_runtime/env.sh`의 `DEVICE_KEYS`와 같게 맞췄다. 다른 핫스팟으로 바뀌면 `ipconfig getifaddr en0` 확인 후 같은 스크립트를 다시 실행한다. 8101을 LAN에 직접 열지 않고 8014만 사설 LAN에 노출한다(인터넷·터널 공개 금지).
- **실제 보드 상태:** 마지막 확인 시점 USB 시리얼 보드가 연결되어 있지 않아(`arduino-cli board list`에 Bluetooth/debug 포트만 있음) 업로드·실측 수신·실제 v3 브리지 왕복은 하지 못했다. 8014 `batches`/`locations` 0건, v3 `gait_batches`/`ingest_receipts`/`elder_locations` 0건이다. 보드 연결 후 `SENSOR_TEST=1` 센서 확인 → 정상 모드 업로드 → 8014 화면 `L/R 정상` → v3 `/api/v1/elders/9/live` 확인 순으로 검증한다.
- **긴급 도움 요청:** SOS는 위치와 무관하게 먼저 전달하고, 이미 위치 권한·동의가 있을 때만 그 시점 위치를 1회 확인하는 조건은 `EMERGENCY_LOCATION_CONTRACT.md`에 정리했다. 현재 v3 라우터에서 SOS `POST /me/reports`는 확인되지 않아 웹·SOS 담당 세션 구현 후 적용·검증해야 한다.

## 7. 현장 실측 절차·CSV 내보내기·상태 구분

### 7-1. 현재 상태 (2026-12-19 05시대)

- 이 환경의 `arduino-cli board list`에는 **ESP32-C3 보드가 연결되어 있지 않다**(Bluetooth/debug 포트만 있음). 따라서 실제 보드 업로드·실측 수신은 **0건**이며, 실측 CSV를 만들지 않았다. 시험 DB의 값은 모두 합성 시험이다.
- 8014 시험 서버는 실제 수신 건수 0, 등록 기기 `SL01-L`/`SL01-R` 상태 `none`이다. 8101 v3 백엔드는 `127.0.0.1` 루프백에만 바인딩되어 ESP32가 같은 Wi-Fi에서 직접 접근할 수 없고, 재기동 후 `/api/v1/ingest/batch`는 빈 본문에 400을 돌려줄 만큼 라우트가 활성화됐지만 실제 9번 수신 데이터는 0건이다. **8014 시험 서버 수신과 v3 DB 저장은 별개**며, 합성 데이터를 v3 시연 DB에 넣지 않는다.
- 8014는 인증 없는 로컬 시험용이므로 인터넷·공인 주소·터널로 공개하지 않는다. 실제 v3 수신은 AI 분석/DB 세션이 8101 재기동 후 사설 LAN 주소 또는 리버스 프록시로 제공한다.

### 7-2. 보드가 연결되었을 때 실측 순서

1. (사람 확인 후) 두 보드의 `secrets.h`가 같은 2.4GHz 핫스팟과 시험 서버(`http://<노트북 IP>:8014/api/v1/ingest/batch` 또는 v3 주소)를 가리키는지 확인한다. 업로드·설정 변경은 대상 기기를 확인한 뒤 한다.
2. `SENSOR_TEST=1`로 무부하·뒤꿈치·발볼·MPU 탈착을 확인하고 `config.h` 임시 기준값을 조정한 뒤 `SENSOR_TEST=0`으로 되돌린다.
3. 관찰자는 `tools/observer_record_template.csv`에 단계별 `start_epoch_ms`/`end_epoch_ms`(노트북·서버 epoch ms와 같은 기준)와 실제 오른발 접촉 수, 양발 총걸음, 무부하 발볼 최댓값 여부를 기록한다. 단계: `no_load`(무부하) → `worn_still`(착용 정지) → `normal_20`(보통 20걸음) → `still_mid` → `slow_20`(느린 20걸음) → `still_end`.
4. `8014`에 수신된 뒤 좌우 CSV를 내보낸다:
   ```bash
   python3 telescopefish-backend-v3/gps/tools/export_session_csv.py      --db telescopefish-backend-v3/gps/var/gps_test.db      --out-dir telescopefish-backend-v3/gps/verification/trial_YYYYMMDD      --origin real_device --observer-csv /path/to/observer_filled.csv
   ```
   - `slipper_left.csv`, `slipper_right.csv`: `epoch_ms_est`, `t_ms`, `time_basis`, `phase`, 원시 MPU 값(`ax_raw` 등), 환산값(m/s², deg/s), FSR 원값, `imu_valid`, `heel_saturated`/`ball_saturated`.
   - `session_meta.json`: 수신 묶음·샘플 수, IMU 누락 수·비율, 뒤꿈치·발볼 포화율, 시간 기준, 첫/마지막 시각, 단계별 포화율, `no_load` 단계의 `no_load_ball_always_max`. 보정 상태는 `uncalibrated_raw`(실제 펌웨어 설정·축은 실기기 확인 필요)로 표시한다.
   - 실측이 0건이면 빈 CSV와 0건 메타만 생성된다. `--origin real_device`는 실제 보드로 받은 경우에만 사람이 지정한다.

### 7-3. 실측·합성·미수신 구분

| 상태 | 센서 카드 | 위치 카드 | 위치 기준 | 추천 문맥 |
|---|---|---|---|---|
| **실측** | `SL01-L`/`SL01-R`이 5초 이내 `정상`, `50행 · 50Hz 확인` | HTTPS에서 동의·수집 후 `전송 중`, 정확도 ≤100m·30초 이내 | `동의한 현재 위치` | 실제 `phone` 위치만 사용 |
| **합성(테스트)** | 테스트 도구가 주입한 배치(실제 보드 아님) — CSV `--origin synthetic_test` | `합성 테스트` 배지, `합성 위치(테스트)` | `합성 위치 기준(테스트 전용)`, `test_only:true` | **제외**(`none`, `synthetic_location_excluded:true`) |
| **미수신** | `없음` 또는 `끊김`(마지막 수신 5초 초과), `seq —` | `동의 전`/`수집 중단`/위치 없음 | `없음` 또는 준비된 `동 중심(폴백)` | `none` 또는 `dong_center` |

- 권한 거부·동의 철회 시 위치 감시를 멈추고 저장 위치를 삭제하며, 화면에는 대체 기준(`동 중심(폴백)` 또는 `없음`)을 표시한다.

## 8. 시험 실행 명령

```bash
# Farming 루트에서
.venv/bin/python -m unittest discover -s telescopefish-backend-v3/gps/tests -p 'test_*.py' -v

g++ -std=c++17 -Wall -Wextra -Werror -o /tmp/test_firmware_reconnect telescopefish-backend-v3/gps/tests/test_firmware_reconnect.cpp
/tmp/test_firmware_reconnect

.venv/bin/python telescopefish-backend-v3/gps/tests/e2e_gps_web.py
.venv/bin/python telescopefish-backend-v3/gps/tests/e2e_gps_webkit.py
```

- `e2e_gps_web.py`는 `/Applications/Google Chrome.app`이 있으면 시스템 Chrome을, 없으면 Playwright Chromium을 쓴다. 실제 모바일 기기 시험이 아니라 Playwright의 위치·권한 모의 기능을 사용한 브라우저 E2E다.
- `verification/`의 스크린샷은 모의 검증 화면이다.
