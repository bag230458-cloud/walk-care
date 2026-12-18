# 03. 지표, 기준선, 점수

- **목표**: 걸음 기록으로 일별 지표, 개인 기준선, 변화 판정, 돌봄 필요도를 계산한다.
- **먼저 끝나야 할 작업**: 00, 02
- **모델**: DeepSeek V4.1 Flash 1214. 끝나면 계산 부분만 Sonnet 5.5로 검토한다.
- **읽을 문서**
  - `docs/tasks/README.md`의 "서버 공통 약속"
  - `CLAUDE.md`의 "분석 기준"
  - `docs/api-db-spec.md`의 `/metrics/daily`, `/score` 응답, "화면이 쓰는 나머지 응답 형식", "기능 명세에 맞춰 추가한 API"의 `baseline.metrics`, `gait_changed`, `gait-profile`, "기기·보행"과 "판정·케이스" 테이블
  - `docs/features/03-worker-detail.md`의 C1, C2, C3, C6
  - `docs/gait-signals.md` 전체 (개인 학습, 자세 이상 규칙의 기준)
  - `ml/features.py`의 닿음·주기 계산 (참고만 한다. 양발 12주기가 필요해 한 발 자료에는 그대로 쓸 수 없다)
- **수정 가능**: `server/app/analysis/**`, `server/tests/test_analysis.py`

## 만들 것

1. `recompute()`: `daily_metrics` → `baselines` → `care_scores` 순서로 계산한다. 1분마다 오늘 값을 다시 계산하는 주기 작업을 둔다.
2. 개인 걸음 판정: 저장된 `gait_profiles`와 최근 구간을 비교해 `deviation`을 만든다. 하루 값은 `gait_changed`, `gait_out`, `gait_valid`다. 공개 자료 모델(`gait_score()`)은 쓰지 않는다.
   - `check_posture()`: `docs/gait-signals.md` 3장의 순서 규칙.
   - `PUT/GET /elders/{id}/gait-profile`.
3. `GET /elders/{id}/metrics/daily`, `/metrics/hourly`, `/score`.
4. 하루가 새로 닫히거나 가상 날짜가 열리면 변화 판정을 한다. 점수가 60 이상이거나 변화가 판정되면 `cases.service.ensure_case()`를 부른다. 수신이 끊긴 대상자는 부르지 않는다.
5. 계산에 쓰는 숫자는 모두 `server/app/analysis/config.py` 한 파일에 둔다.

기준선은 판정하려는 날을 빼고 계산한다. 출처가 다른 기록은 합치지 않는다. MAD가 0이면 나누지 말고 최솟값을 정해 쓴다.

## 점수 계산식 (안. 실행 전에 사람이 확정)

| 항목 | 계산 | 최대 |
| --- | --- | --- |
| 활동 변화 | 최근 7유효일 중앙값(변화가 판정됐으면 판정된 첫날 이후 유효일의 중앙값)이 기준선보다 줄어든 비율 ÷ 60% × 40 | 40 |
| 보행 안정성 | 걸음 시간 변동계수, 좌우 접지 시간 차이, 뒤꿈치→발볼 시간이 각각 기준선보다 나빠진 비율 ÷ 50% × (20 ÷ 3) | 20 |
| 복지 공백 | `virtual_history`에서 이용 중인 서비스가 없으면 30, 1개면 15, 2개 이상이면 0 | 30 |
| 환경 위험 | 중구에 발효 중인 한파·폭염 경보 10, 주의보 6, 없으면 0 | 10 |

## 하지 않을 것

케이스 생성 로직, 히트맵, 재생, 화면.

## 확인

```bash
cd server && python -m pytest tests/test_analysis.py -q
```

- [ ] 기록이 없는 날은 `valid: false`, 값은 `null`이다. 0이 아니다.
- [ ] 유효일 5일 미만이면 `forming`이고 점수를 내지 않는다.
- [ ] 28일 평탄한 자료는 `stable`, 이틀 연속 급감한 자료는 `sudden_drop`, 2주 동안 서서히 준 자료는 `gradual_decline`이다.
- [ ] 평소 4,000걸음이던 사람의 이틀이 1,600, 1,550이면 둘째 날 `sudden_drop`이다.
- [ ] 평소 걷기만 학습한 뒤 같은 사람의 새 평소 걷기는 `normal`, 느린 걷기는 `changed`, 걸음이 모자라면 `unknown`이다.
- [ ] 발을 들어 기울인 동작은 신호가 한 번 나고, 걷기, 서 있기, 값이 빠진 구간에서는 나지 않는다.
- [ ] 항목 점수의 합이 전체 점수와 같고, 항목마다 근거 문장이 있다.
- [ ] 보폭은 항상 `null`이고 이유가 `unverified`다.
- [ ] 시간대별 걸음 수의 합이 그날 걸음 수와 같다.
