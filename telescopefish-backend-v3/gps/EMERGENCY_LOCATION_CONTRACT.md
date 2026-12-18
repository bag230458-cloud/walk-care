# 긴급 도움 요청 시 위치 1회 확인 — 연동 조건

이 문서는 스마트폰의 **긴급 도움 요청(SOS)** 과 **현재 위치 1회 확인**을 분리하기 위한 웹·백엔드 공통 조건이다. 8014 독립 시험 서버에는 SOS 버튼·SOS API를 새로 만들지 않는다. 실제 SOS는 v3 백엔드의 기존/예정 `POST /api/v1/me/reports`(`kind:"sos"`)가 담당한다.

## 1. 원칙

1. **SOS가 먼저다.** 위치 확인은 SOS 전송을 막거나 지연시키지 않는다. 위치 권한 거부·측정 실패·시간 초과·동의 없음이어도 SOS는 정상 전달되어야 한다.
2. **권한이 이미 있는 경우에만 한 번 확인한다.** SOS 시점에 새 위치 권한 팝업을 띄우지 않는다. 브라우저 권한이 이미 `granted`이고 v3 위치 동의가 유효할 때만 `getCurrentPosition`을 **딱 한 번**(`maximumAge: 0`, `timeout: 5000`, `enableHighAccuracy: true`) 호출한다. `watchPosition`·백그라운드 추적·재시도 루프는 쓰지 않는다.
3. **확인한 그 시점의 위치만 보낸다.** 성공한 경우에만 `captured_at`과 함께 v3 `POST /api/v1/elders/{id}/location`으로 보낸다. 실패 시 이전 위치를 SOS 위치로 재사용하거나 지어내지 않는다.
4. **실패는 SOS를 막지 않는다.** 위치 실패 사유는 `permission_denied`, `unavailable`, `timeout`, `consent_absent`, `accuracy_too_low`, `stale_fix` 중 하나로 클라이언트에서만 구분하고, SOS 요청 본문·알림·로그에는 좌표를 넣지 않는다.
5. **전달 범위:** 담당 복지사 화면은 SOS 케이스와, 유효한 동의 위치가 있으면 위치 메타(수신 시각·정확도·유효기간)를 함께 본다. 보호자 화면·알림·LLM·RAG 질의에는 위치를 넣지 않는다. 위치가 없으면 기존 동 중심 기준·미수신 표시로 폴백한다.

## 2. 호출 순서 (권장)

```text
[어르신이 긴급 도움 요청 확인]
  1) SOS 전송 시작: POST /api/v1/me/reports {kind:"sos"}  (Bearer elder)  ← 위치 결과를 기다리지 않음
  2) (병렬, 이미 권한·동의가 있을 때만) getCurrentPosition 1회, 최대 5초
       성공 & accuracy_m <= v3 LOCATION_MAX_ACCURACY_M(기본 200m)
         → POST /api/v1/elders/{id}/location {lat,lng,accuracy_m,captured_at}  (Bearer elder)
       거부/실패/시간 초과/정확도 초과
         → 위치 전송 생략, 사유만 로컬 상태에 기록
  3) SOS 응답/케이스 인계는 1)의 결과만으로 완료 처리
```

- 현재 v3 위치 API는 `PUT /elders/{id}/location-consent`, `POST/GET/DELETE /elders/{id}/location`이며 `elder` 또는 `admin` 토큰이 필요하다(`server/app/locations/router.py`).
- SOS `POST /api/v1/me/reports`는 이 문서 작성 시점 v3 라우터 목록에서 확인되지 않았다(케이스·안부·SOS 담당 세션 구현 필요). SOS 경로가 준비되기 전에는 이 조건을 적용한 end-to-end 검증을 완료로 표시하지 않는다.
- 8014 시험 환경에서 실제 `phone` 위치를 v3로 넘기는 로컬 도구는 `gps/tools/v3_location_bridge.py`다. 이 브리지는 `source="phone"`만 미러링하며 합성 위치·합성 동의는 v3로 보내지 않는다. 긴급 SOS 위치도 같은 v3 위치 API를 쓰므로, 브리지를 거치는 시험 환경에서도 동일한 동의·정확도·TTL 조건을 받는다.

## 3. 수용 시험표 (구현 후)

| 상황 | SOS 전달 | 위치 API | 화면·기록 |
|---|---|---|---|
| 위치 동의 O + 권한 `granted` + 측정 성공·정확도 정상 | 성공(위치와 무관) | `POST location` 1회, `captured_at`은 SOS 시점 | 복지사: SOS + 위치 메타. 좌표는 알림·로그·LLM에 없음 |
| 위치 권한 거부 | 성공 | 호출 안 함(팝업도 띄우지 않음) | 사유 `permission_denied`, 동 중심/미수신 폴백 |
| 권한은 있으나 측정 불가 | 성공 | 1회 시도 후 실패 | 사유 `unavailable`, SOS 유지 |
| 5초 시간 초과 | 성공 | 1회 시도 후 중단 | 사유 `timeout`, SOS 유지 |
| 위치 동의 없음/철회 | 성공 | 호출 안 함 | 사유 `consent_absent`, 위치 저장 안 함 |
| 정확도 한도 초과(예: 250m > 200m) | 성공 | 호출하지 않거나 서버가 거절 | 사유 `accuracy_too_low`, 이전 위치 재사용 안 함 |
| 같은 SOS 60초 내 재클릭 | 기존 SOS 1건 유지 | 위치 재시도 안 함 | 중복 케이스·중복 위치 없음 |
| SOS 후 위치만 늦게 도착 | SOS 이미 전달됨 | 유효할 때만 저장 | SOS 케이스는 위치를 기다리지 않음 |

## 4. 현재 구현 상태

- **구현됨:** v3 위치 동의·저장·조회·삭제 API, 8014 시험 화면의 동의·1회성 현재 위치 전송(HTTPS), `v3_location_bridge.py`(실제 위치만 v3로 미러링, 합성 제외, 철회 시 v3 동의 해지).
- **미구현/확인 필요:** SOS `POST /api/v1/me/reports` 라우트와 SOS 시 위치 1회 확인을 호출하는 웹 코드는 이 세션 범위 밖이며, 작성 시점 v3 라우터에서 확인되지 않았다. 실제 아이폰·안드로이드에서 권한 거부/시간 초과 동작은 실기기 검증이 필요하다.
- **하지 않은 것:** 8014 시험 서버에 별도 SOS API를 만들거나, SOS 테스트를 이유로 실제 v3 시연 DB에 합성 위치·합성 SOS를 넣지 않았다.
