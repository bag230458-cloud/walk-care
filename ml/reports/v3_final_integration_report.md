# v3 최종 통합·RAG 추천·발표 시연 검증 보고

기준 시각: 2026-12-19 KST, 대상: `telescopefish-backend-v3` + 로컬 시연 DB(`hyojasin_v3.care_app`) + `web_v3`(8100) / FastAPI(8101).

## 1. 데이터·출처 구분

| 구분 | 내용 |
| --- | --- |
| 실제 공공데이터 | `welfare_services` 134건, `places` 52건, `rag_documents` 252건, `rag_chunks` 255건. `central`/`local`/`meal`은 2026-12-19 05:03 KST live 조회(일부 기존 sample 포함), `facility`는 제공 API 오류로 기존 sample 유지. 실제 키 값은 기록하지 않음. |
| 가상 시연 데이터 | 어르신 B(`elder_id=2`, `is_demo=true`)의 `daily_metrics.source='virtual'` 30일: 28일 평소(주간 패턴 3,400~4,600, 중앙값 4,000·MAD 400) + 최근 2일 1,900·1,850걸음. 실제 슬리퍼 대상자 9번의 측정·케이스·추천 데이터는 0건. |
| 실제 분석 | `analysis.service.recompute`: `trend=sudden_drop`, `change_date=2026-12-18`, `score_range 50~65`(활동 35 + 안정성 0 + 복지 공백 15~30 + 환경 0, level range low~watch). 복지 공백은 미확인 기존 이용 이력 때문에 확정하지 않고 범위로 표시. |
| 실제 RAG 검색 | `agent.service.agent_ask`: 공공데이터 BM25 검색(`rag_retrievals` 저장), 서비스별 1~3개·200자 이하 원문 인용을 실제 청크와 일치하도록 저장. |
| 생성형 AI | `OPENROUTER_API_KEY` 미설정으로 실제 외부 LLM 호출 없음(`llm='skipped'`, `answer=null`, `note='설명 없이 규칙으로 고른 결과입니다'`). 규칙 기반 추천 이유/요약이며 모의 LLM 응답으로 실제 호출을 대체한 기록 없음. |

## 2. 구현 변경

- 추천 판단 4기준 + 걸음새 미확인: `agent/classify.py`에 `gait_status`, `recommendation_focus` 추가, 걸음새 미확인 시 `measured/type=null`·복지사 추가 판단 안내. `PATCH /api/v1/cases/{id}`로 `need_type`/facts 저장 및 `reclassify`.
- 추가 확인 정보: `meal_difficulty`, `outing_difficulty`, `loneliness`(cases facts 확장 키, 기존 CHECK 호환), `POST /api/v1/me/reports`(어르신 보고: `no_meal`→식사 어려움, `lonely`→외로움), 기존 이용 서비스(`virtual_history`·`service_links`) 반영. 미확인 항목은 `unconfirmed`에 표시.
- 기존 이용 서비스: 중복 신청 대신 `group='excluded'` + "기존 서비스 점검·지원 내용 조정·재상담" 안내(`existing_service_guidance`), 보호자·승인 대상에서 제외.
- 복지 공백: 일상생활 및 이동 지원·안전 확인·사회참여·식사 지원 4개 영역 중 필요한 영역의 미충족 비율 × 30점. 같은 영역 다중 서비스는 1회만 계산. 이용 여부 미확인은 `min_points~max_points` 범위, `missing`에 `welfare_gap`.
- 환경 위험: 한파·폭염 특보 없음 0 / 주의보 6 / 경보 10. `cache_status(weather)` 오류·미조회 시 0~10점 범위와 `missing: environment`.
- 원문 인용: `agent/service.py`가 후보별 검색을 보장하고 1~3개 인용(각 ≤200자, 실제 검색 청크 부분문자열)을 `quotes`로 저장. `recommendations` 응답(worker/guardian)에 `quotes`와 출처·조회 시각 포함. 서비스 인용이 없으면 신뢰도 `low` 및 승인 409.
- 케이스/보고 라우터: `GET/PATCH /cases`, `GET /cases/{id}`, `POST /me/reports` 활성화. 8101 백엔드는 변경 반영을 위해 이번 세션에서 백업 후 재기동(현재 실행 중).

## 3. 발표 데이터 상태 (`care_app`, 승인 전)

- 백업: `v3_runtime/backups/v3_demo_before_rag_scoring_20261219-053334.dump` (변경 전), 기존 `v3_demo_initial_pending_20261219-052044.dump` 등 보존.
- 어르신 B: `case_id=6`, `agent_run_id=8`, 추천 14건 모두 `review_status='pending'`.
  - 서비스 4건: 141 노인맞춤돌봄서비스(`excluded`, 기존 요양등급 사실상 함께 이용 불가), 142 노인일자리 및 사회활동 지원사업(`first`, 인용 3), 143 안부살핌 우편서비스 사업(`first`, 인용 1), 144 정신건강 심리상담 바우처사업(`check`, 인용 1). 모두 `data_confidence.level='high'`, 인용 원문 일치 검증 통과.
  - 시설 10건(시설 7 + 무료급식소 3).
- 보호자1의 승인 전 `GET /me/recommendations`는 0건. 9번 시연자 daily/gait/케이스 0건.
- 검증용 임시 사본에서만 142 승인(+보호자 안내), 143 반려, 144 보류, 141 제외 보류 → 보호자1만 승인 1건 조회 → 신청 도움 요청 1회·중복 409/새로고침 유지 → 복지사 요청 확인 및 `application_in_progress` 단계 전이까지 브라우저(Playwright, JS 오류 0)와 DB에서 확인. 발표용 `care_app`은 승인 전 상태로 유지.

## 4. 검증 결과

- 서버 테스트: `tests/test_rag_scoring.py` 5개 추가 포함 전체 **113 passed** (실제 PostgreSQL 임시 스키마).
- 센서 수신 중단 시나리오: 수신 이력이 오래된(stale) 9번 대상자에 대해 `blocked='no_signal'`, 추천 0건·`recommendation_items` 0건, 보호자 목록 0건 확인.
- 브라우저 전체 흐름(격리 사본·8200대 임시 포트): 로그인·실시간 센서 표시/갱신·추천 검토/승인·보류·반려·보호자 승인 1건 비노출/노출·신청 도움 요청·새로고침 유지·복지사 요청 확인/단계 전이 모두 통과. 기록 `v3_runtime/verification_real_flow.json`.
- 8100/8101 실서버: 승인 전 화면·9번 미수신 표시·보호자 0건 확인, 기존 8000/8020/8014 서버는 유지.

## 5. 남은 범위

- 실제 생성형 AI 호출(키 설정 시)과 그 결과의 별도 검증, 운영 Supabase/Render 배포, 실제 기관 접수·알림 Push, 실기기 실측 데이터 검증은 미실시.
- `center`/`local`/`meal` 공공데이터는 05:03 KST 조회 캐시 기준이며 이후 변동은 재수집 필요.
