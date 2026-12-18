# RAG 검색·추천 독립 검증 결과

- 검색 정확도(Recall@5): **1.00**
- 추천 적합성: **1.00** (10/10)
- 근거 일치율(cited_from 식별자): **1.00** (145/145)
- 중복 추천률: **0.00** (중복 0건)
- 규칙+검색 평균 응답 시간(로컬): **0.927 ms**
- BM25 검색 평균 시간(로컬): **3.081 ms**

## 검색 질의 결과

| 질의 | Recall@5 | top1 |
| --- | ---: | --- |
| 식사 | 1 | 이대종합사회복지관 / facility |
| 외출 | 1 | 서울중구시니어클럽 / facility |
| 방문요양 | 1 | 남산재가방문요양 / facility |
| 사회적 고립 | 1 | 안부살핌 우편서비스 사업 / summary |

## 시나리오 및 추천 규칙 검증

| 이름 | 통과 | 분류 | 안전 | 추천 수 |
| --- | --- | --- | --- | ---: |
| normal_walking | PASS | steady | False | 0 |
| sudden_drop | PASS | outing | True | 15 |
| gradual_decline | PASS | outing | False | 14 |
| unstable_gait | PASS | unstable | False | 6 |
| fall_suspect | PASS | unstable | True | 7 |
| long_still | PASS | steady | True | 1 |
| sensor_down | PASS | no_signal | False | 0 |
| mobility_ltc_yes | PASS | None | - | 34 |
| mobility_ltc_no_low_income_no | PASS | None | - | 34 |
| mobility_virtual_using | PASS | None | - | 34 |
