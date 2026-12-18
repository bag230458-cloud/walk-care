# RAG 추천 품질 추가 검증 보고서 (기존 평가 결과 보존)

이 보고서는 기존 `evaluation/` 결과를 덮어쓰지 않고 별도로 수행한 추가 검증이다. 실제 공공 API 키가 없어 **로컬 PostgreSQL에 적재한 공공데이터 샘플** 기준으로 검증했고, LLM은 실제 호출하지 않고 **모의 전송기/필터 단위 검증**으로 구분했다.

## 1. 실제(로컬 DB·규칙·원문 대조) 검증 결과

| 항목 | 결과 | 비고 |
| --- | ---: | --- |
| 신규 상황 수 | 49 | 기존 평가와 겹치지 않는 추가 fixture |
| 상황 분류 정확도 | 1.000 | 49/49 |
| 개인화 적합성 | 1.000 | 5/5 |
| 공공 원문·근거 일치율 | 1.000 | 771/771 추천 |
| 자격·그룹 규칙 일치율 | 1.000 | 771/771 추천 |
| 관련 없는 추천 | 0 | 0이면 통과 |
| 근거 없는 설명 | 0 | 0이면 통과 |
| 중복 추천 | 0 | 중복률 0.000 |
| 신규 질의 Recall@5 | 1.000 | 6개 추가 질의 |
| 규칙+검색 평균 응답 시간 | 0.979 ms | 로컬, LLM 제외 |
| BM25 검색 평균 시간 | 4.412 ms | 로컬 |

### 신규 질의 검색 결과

| 질의 | Recall@5 | top1 |
| --- | ---: | --- |
| 기초연금 | 1 | 기초연금 / summary |
| 에너지바우처 | 1 | 에너지바우처 / summary |
| 독거노인 응급안전 | 1 | 독거노인·장애인 응급안전안심서비스 / summary |
| 안부살핌 우편 | 1 | 안부살핌 우편서비스 사업 / summary |
| 노인일자리 | 1 | 노인일자리 및 사회활동 지원사업 / summary |
| 재가급여 | 1 | 재가급여 / summary |

### 신규 상황 분류·추천 결과

| 상황 | 범주 | 통과 | 분류 | 안전 | 추천 수 |
| --- | --- | --- | --- | --- | ---: |
| normal_1 | normal_walking | PASS | steady | False | 0 |
| normal_2 | normal_walking | PASS | steady | False | 0 |
| normal_3 | normal_walking | PASS | steady | False | 0 |
| normal_4 | normal_walking | PASS | steady | False | 0 |
| normal_5 | normal_walking | PASS | steady | False | 0 |
| sudden_drop_1 | sudden_drop | PASS | outing | False | 14 |
| sudden_drop_2 | sudden_drop | PASS | mobility | False | 34 |
| sudden_drop_3 | sudden_drop | PASS | outing | False | 14 |
| sudden_drop_4 | sudden_drop | PASS | outing | False | 14 |
| sudden_drop_5 | sudden_drop | PASS | mobility | False | 34 |
| sudden_drop_6 | sudden_drop | PASS | outing | False | 14 |
| gradual_decline_1 | gradual_decline | PASS | outing | False | 14 |
| gradual_decline_2 | gradual_decline | PASS | mobility | False | 34 |
| gradual_decline_3 | gradual_decline | PASS | outing | False | 14 |
| gradual_decline_4 | gradual_decline | PASS | outing | False | 14 |
| gradual_decline_5 | gradual_decline | PASS | mobility | False | 34 |
| lr_balance_gait_true | left_right_balance | PASS | unstable | False | 6 |
| lr_balance_gait_false | left_right_balance | PASS | steady | False | 0 |
| lr_balance_with_drop | left_right_balance | PASS | outing | False | 14 |
| lr_balance_with_long_still | left_right_balance | PASS | unstable | True | 7 |
| long_still_1 | long_still | PASS | steady | True | 1 |
| long_still_2 | long_still | PASS | unstable | True | 7 |
| long_still_3 | long_still | PASS | outing | True | 15 |
| long_still_4 | long_still | PASS | mobility | True | 34 |
| fall_suspect_1 | fall_suspect | PASS | unstable | True | 7 |
| fall_suspect_2 | fall_suspect | PASS | mobility | True | 34 |
| fall_suspect_3 | fall_suspect | PASS | unstable | True | 7 |
| fall_suspect_4 | fall_suspect | PASS | mobility | True | 34 |
| sensor_state_1 | sensor_error | PASS | no_signal | False | 0 |
| sensor_state_2 | sensor_error | PASS | no_signal | False | 0 |
| sensor_state_3 | sensor_error | PASS | no_signal | False | 0 |
| sensor_state_4 | sensor_error | PASS | few_days | False | 0 |
| sensor_state_5 | sensor_error | PASS | None | False | 0 |
| sensor_state_6 | sensor_error | PASS | mobility | False | 34 |
| sensor_state_7 | sensor_error | PASS | steady | False | 0 |
| complex_mobility_safety | complex | PASS | mobility | True | 34 |
| complex_outing_safety | complex | PASS | outing | True | 15 |
| complex_mobility_ltc_yes | complex | PASS | mobility | True | 34 |
| complex_mobility_ltc_no_low_no | complex | PASS | mobility | True | 34 |
| complex_mobility_using_history | complex | PASS | mobility | True | 34 |
| personal_baseline_4000 | personalization | PASS | outing | False | 14 |
| personal_baseline_3000 | personalization | PASS | steady | False | 0 |
| personal_facts_ltc_yes | personalization | PASS | mobility | False | 34 |
| personal_facts_ltc_no | personalization | PASS | mobility | False | 34 |
| personal_facts_income_no | personalization | PASS | mobility | False | 34 |
| personal_history_using | personalization | PASS | mobility | False | 34 |
| personal_history_unknown | personalization | PASS | mobility | False | 34 |
| personal_lives_alone_yes | personalization | PASS | steady | True | 1 |
| personal_lives_alone_no | personalization | PASS | steady | True | 1 |

### 개인화 검증

| 검사 | 결과 |
| --- | --- |
| baseline_change | PASS |
| ltc_grade_switch | PASS |
| low_income_no_check | PASS |
| virtual_history_using | PASS |
| lives_alone_switch | PASS |

## 2. 모의(가짜 LLM 응답 필터) 검증 결과

실제 LLM은 호출하지 않았고, 공격적/오류 응답을 서버 필터에 입력한 모의 검증이다.

- 통과: 6/6

| 검사 | 결과 |
| --- | --- |
| 없는_서비스_ID | PASS |
| 자격확정_진단문장_제거 | PASS |
| 다른_청크_인용_거부 | PASS |
| 정상_응답_보존 | PASS |
| 전화번호_질문_차단_마스킹 | PASS |
| 원문지시문_후보변경_없음 | PASS |

## 3. 데이터·공공 API 환경

- 적재된 샘플 데이터: 복지서비스 134건, 장소 52건(급식소 18건), 활성 RAG 문서 192건, 청크 192건.
- 실제 공공 API 키 존재 여부: False / 네트워크 도달: True / 실제 호출 수: 0.
- 실제 API 수집은 키가 없어 실행하지 않았으며, 사용 가능한 공개 샘플(`data/samples/**`, `data/place-samples.json`)을 확장 적재했다. 실제 API 응답 검증과 운영 Supabase 검증은 미검증 항목이다.

## 4. 검증 한계

- 49개 상황과 6개 질의는 사람이 작성한 합성 fixture이며 실제 노인·복지사의 라벨 데이터가 아니다.
- 자격·그룹 일치 검사는 `service-matching.json` 규칙을 별도로 재구현해 대조한 것이므로, 규칙 자체의 현장 타당성(실제 수급 자격)을 검증한 것은 아니다.
- 모의 LLM 필터 검증은 가짜 응답을 필터에 넣은 단위 검증이며 실제 LLM의 품질·환각·지연·비용을 검증하지 않았다.
- 실기기 원시 센서, 스마트폰 위치 동의/권한, 실제 공공 API, 운영 Supabase, 브라우저는 미검증이다. 따라서 100% 수치는 현재 fixture 안에서의 회귀 통과율이며 실제 서비스 품질 보증이 아니다.
