# 수집 품질·결측 처리 계약

상태: 설계 v3. 담당 B05, 조회 투영 B02, DB 제약 B01. 공개 API 필드 추가 없음.

## 기존 필드 사용

| 필드 | 계산·의미 |
| --- | --- |
| wear_min | 같은 KST 날짜·같은 source에서 어느 한 발이라도 worn=true인 **서로 다른 분의 수**. 양발을 더해 두 배로 만들지 않음 |
| valid | slipper/replay는 demo-1 기준 wear_min>=60. 운영 검증이 끝난 기준으로 주장하지 않으며 config.py에서 관리 |
| missing_reason | no_data, insufficient_wear, one_side, saturated, unverified 등의 원인을 필드별로 기록 |
| collection.status | withdrawn/virtual/none/ok/stale. 최근 통신 상태이며 하루 valid와 별개 |

웨어 분은 센서로 확인한 착용 분의 수이고 정밀한 착용 초가 아니다. 수신이 없는 분의 worn을 true로 보간하지 않는다. 하루에 해당 source의 minute_stats가 없으면 wear_min=null이다. 관측 행이 있고 모두 worn=false로 확실하면 wear_min=0이다. worn이 모두 null이면 wear_min=null이다. true와 null이 섞이면 확인된 true 분만 세고 미확인 착용 상태를 missing_reason.wear_min="partial_wear"로 표시한다. 이 경우 valid=false로 두어 하루 통계가 정상인 것처럼 사용하지 않는다.

## 결측과 낮은 활동 구분

- minute_stats 자체가 없는 날은 steps=null, valid=false, missing_reason.all="no_data"다.
- 수집된 분의 step 값이 전부 null이면 steps=null이다. SQL SUM의 null을 COALESCE로 0으로 바꾸지 않는다.
- 기록이 있는 분에서 실제 0걸음을 관측한 경우에만 0을 저장한다. 관측되지 않은 분을 0걸음으로 보충하지 않는다.
- worn=true이고 steps가 확인된 분으로 wear_min>=60을 채우지 못하면 valid=false다. 착용 60분 이상이어도 관측 step null이 있으면 valid=false이고 missing_reason.steps="partial_data"다. 낮은 착용시간은 insufficient_wear로 표시한다. 기존 착용분 기준을 충족해도 다른 지표의 결측은 해당 항목별로 남긴다.
- valid=false인 날에도 확인한 걸음 합계는 응답할 수 있지만, 기준선과 급락/점진 하락 판정에서는 제외한다. 하루 동안 얼마나 기록했는지 모른다는 사실을 함께 남긴다.
- 한 발만 들어오면 그 발의 실제 heel_strike 기반 걸음은 셀 수 있다. 좌우 비교 지표는 null/one_side다. 두 발의 heel_strike는 각각의 실제 걸음이므로 steps는 합하고, 착용·활동 분은 분 집합의 합집합으로 센다.
- 현재 stale이면 새 위험 신호를 만들지 않는다. 보존된 과거 지표는 과거 데이터이며, 수집이 끊긴 것을 걸음 급락으로 처리하지 않는다.

## virtual·replay

- virtual의 일별 valid는 공개된 시연 fixture를 사용한다. wear_min과 시간대 활동을 만들어 넣지 않는다. valid=true이면서 wear_min=null인 가상 기록은 실측이 아니라는 source로 구분한다.
- replay는 입력 자료에서 확인 가능한 착용/유효 구간만 사용한다. 원본에 착용 여부가 없으면 이를 추정 사실로 만들지 말고 변환 규칙·검증 범위를 보고한다.
- source별 행·기준선·점수를 분리한다. 다른 출처의 착용 시간으로 valid를 채우지 않는다.

## coverage_pct 보류

현재 운영의 기대 착용시간·정상 수집 간격·실제 장비 검증이 없으므로 coverage_pct 컬럼과 API 필드를 추가하지 않는다. 임의의 24시간을 분모로 삼아 정상/이상을 단정하지 않는다. 이후 기대 수집시간과 품질 기준을 정한 뒤 별도 계약으로 추가한다.

## 인수 기준

1. 양발이 같은 60분에 기록되면 wear_min=60이며 120이 아니다.
2. 기록 없음과 관측된 0걸음이 구분된다.
3. 59분 착용은 valid=false, 60분 정상 관측은 valid=true인 demo-1 테스트가 있다.
4. worn 미확인·steps 일부 누락은 valid=true로 통과시키지 않는다.
5. virtual은 null 착용시간을 실측으로 위장하지 않고 fixture의 valid를 보존한다.
6. stale인 대상자는 수집 확인으로 표시되고 자동 급락 사건이 생성되지 않는다.
