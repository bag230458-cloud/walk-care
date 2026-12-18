# 8014 GPS 시험 서버 → 8101 v3 센서 브리지

## 흐름

```
실제 슬리퍼(ESP32) --POST /api/v1/ingest/batch + X-Device-Key--> 8014 (독립 GPS 시험 서버, SQLite batches)
  - 8014 화면: 기존 그대로 수신 상태 표시(변경 없음)
  - 8101 v3 `app.ingest.bridge.sync_from_gps_db` job(1초 간격):
      GPS_BRIDGE_DB SQLite의 새 batches를 읽어 v3 `receive_batch()`로 전달
      - v3 devices 테이블의 device_id/side/elder_id 일치 확인(시연자 9번 양발)
      - v3 DEVICE_KEYS로 내부 기기 인증
      - ingest_receipts에 이미 있으면 skip, (device_id, boot, seq) 중복은 v3가 거부
      - v3 gait 동의 철회 시 저장하지 않음(정상 ingest 경로와 동일)
```

## 설정

- `GPS_BRIDGE_DB`: 8014가 쓰는 SQLite 파일 경로. 비어 있으면 job은 동작하지 않는다.
- 로컬 `v3_runtime/env.sh`에는 `$V3_RUNTIME_DIR/../telescopefish-backend-v3/gps/var/gps_test.db`로 설정되어 있다.
- 배포 환경에서는 쓰지 않으면 된다(경로에 로컬 GPS 시험 DB가 없으면 job이 조용히 0건 처리).

## 중복·실측/합성 분리

- 8014는 `(device_id, boot, seq)` UNIQUE로 중복 배치를 저장하지 않고 `duplicate:true`를 반환한다.
- 브리지는 v3 `ingest_receipts`를 먼저 조회해 이미 전달된 배치는 `receive_batch`를 호출하지 않는다. v3 재시작으로 커서가 초기화돼도 기존 배치는 skip된다.
- **실측 DB(`gps/var/gps_test.db`)에 합성 테스트 배치를 넣지 않는다.** 합성 검증은 별도 임시 SQLite·임시 v3 DB/포트에서 수행한다. 시연 DB `care_app`의 `gait_batches`/`ingest_receipts`는 2026-12-19 05:2x 기준 0건(실기기 미수신)이다.
- 브리지는 SQLite에서 `elder_id`와 `side`를 다시 대조하므로 8014 페어링이 v3 기기 등록(시연자 9번)과 다르면 해당 행을 건너뛴다.

## 2026-12-19 점검 결과 (실제 장비 없음)

| 항목 | 확인 결과 |
|---|---|
| v3 기기 등록 | `SL01-L`/`SL01-R` 모두 `elder_id=9`, side L/R, `DEVICE_KEYS` 해시와 DB `devices.key_hash` 일치 |
| 8014 실행 옵션 | 기본 `--device-keys`(시험용 `local-test-key`)로 기동 중. 실제 펌웨어 `secrets.h`의 `DEVICE_ID`는 `SL01-L`이고 키가 8014 기본키·v3 `DEVICE_KEYS` 어느 것과도 일치하지 않음(실값 비출력). 실제 보드 사용 전 사람 확인 후 8014 `--device-keys`/펌웨어 `secrets.h` 정렬 필요. 오른발 보드용 `DEVICE_ID=SL01-R` 설정 파일도 별도 확인 필요 |
| 펌웨어 수신 주소 | `secrets.h`의 `SERVER_URL`이 `http://192.168.0.10:8014/api/v1/ingest/batch`로 현재 노트북 LAN IP(`10.40.8.169`)와 다름. 실제 보드 업로드 전 사람이 대상 기기 확인 후 변경 |
| 네트워크 | 8014는 `*:8014` 바인딩, LAN `http://10.40.8.169:8014/api/v1/health` 200. 8100/8101은 `127.0.0.1` 루프백 전용(같은 LAN에서 직접 접근 불가)이나 브리지가 8101 내부에서 동작하므로 기기는 8014 LAN 주소만 사용 |
| 실제 수신 | 8014 SQLite `batches` 0건, v3 `gait_batches`/`ingest_receipts` 0건 — 실제 보드/핫스팟 없이 검증 불가 |
| 합성 격리 E2E | 임시 DB·임시 포트(18014/18101)에서 양발 합성 배치 전송 → 8014 화면 센서 L/R `ok/online` → 브리지 경유 v3 `gait_batches=2`, `/elders/9/live` 양발 25Hz 샘플 확인 → 동일 seq 재전송 `duplicate:true` 및 v3 2건 유지 → 잘못된 키 401·v3 0건 추가 |
| 단위 테스트 | `tests/test_gps_bridge.py` 3개: 1회 미러링/재폴링 무시/재시작 receipt skip/잘못된 side skip/job 등록·env 미설정 비활성 |
