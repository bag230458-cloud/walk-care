# 공공데이터 API 목록 (28조 · 걸음으로 잇는 돌봄)

> 담당: 박지성 · 작성일 2026-12-17 · 사업수행계획서 5차 수정본(서버 Render, DB PostgreSQL, ESP32-C3 슬리퍼) 기준
> 인증키는 이 파일에 적지 않는다. 키는 팀 비공개 채널로 따로 받고, 각자 로컬 `.env` 파일에만 넣는다. (사업수행계획서 6-2)

## 인증키 사용법

data.go.kr 인증키 1개(계정 기준)로 아래 API를 모두 호출한다(8번은 활용신청 후 같은 키로 호출). 마이페이지 → 데이터활용 → Open API → 활용신청 현황 → API 하나 클릭 → 서비스 정보의 "일반 인증키"에서 확인한다. 화면에 키가 한 줄만 보이면 그 값을 `DATA_GO_KR_KEY_DECODING`에 넣고, `ENCODING`은 비워 둔다(필요하면 코드에서 `urllib.parse.quote(key, safe='')`로 만든다).

```env
# .env  (Git에 올리지 않음: .gitignore에 .env 추가)
DATA_GO_KR_KEY_ENCODING=여기에_인코딩_키
DATA_GO_KR_KEY_DECODING=여기에_디코딩_키
KAKAO_REST_API_KEY=여기에_카카오_REST_API_키
KAKAO_JS_KEY=여기에_카카오_JavaScript_키
```

- `requests`의 `params`로 넘길 때는 원래 키(디코딩 키)를 쓴다. URL 문자열에 직접 이어 붙일 때만 인코딩된 키를 쓴다. 키에 `%`가 들어 있으면 이미 인코딩된 키다.
- `SERVICE_KEY_IS_NOT_REGISTERED` 오류는 키가 아직 반영되지 않은 것. 1~2시간 뒤 다시 시도하거나 다른 키(인코딩/디코딩)로 바꿔 본다.
- 개발계정 하루 트래픽: 중앙부처복지서비스 **100건**, 지자체복지서비스 **1,000건**, 나머지 10,000건. 조회 결과는 반드시 캐시하고, 에이전트는 캐시만 읽는다.

## 데이터 목록

| # | 데이터 | 제공기관 | 형태 | 승인 | 우리 서비스에서 쓰는 곳 |
| --- | --- | --- | --- | --- | --- |
| 1 | 중앙부처복지서비스 (15090532) | 한국사회보장정보원 | Open API | 승인 (일 100건) | 받을 수 있는 복지서비스 후보, 지원 대상, 신청 방법 → 복지 공백 판단, 에이전트 도구 ①② |
| 2 | 지자체복지서비스 (15108347) | 한국사회보장정보원 | Open API | 승인 (일 1,000건) | 지역(서울 중구) 복지서비스 후보 → 에이전트 도구 ①② |
| 3 | 사회서비스 제공기관 정보 검색_GW | 한국사회보장정보원 | Open API | 승인·작동 확인 | 중구 제공기관(기관명, 사업·서비스, 주소, 연락처) → 매칭 화면·지도, 에이전트 도구 ③ |
| 4 | 사회서비스 공통코드 조회_GW | 한국사회보장정보원 | Open API | 승인·코드 확인 완료 | 서울 001, 중구 3010000, 사업구분 코드 → 3번 API 조회 파라미터 |
| 5 | 사회복지시설정보서비스 현황 | 한국사회보장정보원 | Open API | 승인·작동 확인 (중구 79건) | 중구 노인복지시설 목록·주소·연락처 → 에이전트 도구 ③, 지도 |
| 6 | 전국무료급식소 표준데이터 | 행정안전부(지자체 제공) | Open API + CSV | 승인·작동 확인 | 급식소 위치(위도·경도), 급식 요일·시간·대상 → 인근 급식소 안내 |
| 7 | 기상특보 조회서비스 (getPwnCd) | 기상청 | Open API | 승인·작동 확인 | 한파·폭염 특보 → 돌봄 필요도 점수의 환경 위험 항목 |
| 8 | 자원정보서비스 현황 (15001839) | 한국사회보장정보원 | Open API | 승인·작동 확인 (중구 1건, 아동 돌봄) | 사회복지시설의 민간자원(후원·봉사)과 자원별 제공서비스 → 에이전트 도구 ③ "민간 자원" (계획서 5차 5-2 추가) |

## 데이터별 요청 정보

각 API 상세 페이지의 "요청주소"와 "요청변수"를 보고 채운다. 확인 못 한 칸은 비워 둔다.

### 1. 중앙부처복지서비스
- End Point: `https://apis.data.go.kr/B554287/NationalWelfareInformationsV001`
- 응답 형식: XML. 구조는 지자체와 같다(목록 `<wantedList>` / `<servList>`, 상세 `<wantedDtl>`, 성공 `resultCode 0`).
- **일일 트래픽이 목록 100건, 상세 100건으로 가장 적다.** 테스트 호출도 한도를 쓰므로 아껴 쓴다. 한도는 자정에 초기화되므로 현장(18일 19:00~19일 08:00)에서는 자정 전과 후로 두 번 쓸 수 있다.
- 코드표는 지자체복지서비스와 같다(생애주기 006 노년, 관심주제 120 보호·돌봄 등).
- 결과코드: 0 성공, 10 요청변수 오류, 40 결과 없음.
- **빈 값 파라미터를 보내면 `resultCode 10`이 난다** (2026-12-17 확인). 쓰지 않는 요청변수는 URL에서 아예 빼야 한다(`age=`처럼 값 없이 붙이지 않는다). 코드에서는 값이 있는 항목만 params에 넣는다.
- 기초연금, 노인맞춤돌봄, 에너지바우처 같은 **전국 사업**이 여기 있다. 중구 지자체 서비스가 4건뿐이라 추천 후보 대부분은 여기서 나온다.

**① 복지서비스 목록조회 `/NationalWelfarelistV001`**

| 요청변수 | 우리 값 | 설명 |
| --- | --- | --- |
| serviceKey | `.env`의 키 | 인증키 |
| callTp | `L` | **필수.** 목록은 L |
| pageNo / numOfRows | 1 / 100 | **pageNo도 반드시 넣는다.** 100건씩 받는다 (노년 130건 → 2페이지) |
| lifeArray | `006` (노년) | 생애주기 |
| trgterIndvdlArray | 비움 | 가구유형 |
| intrsThemaArray | 비움 | 관심주제 (지자체처럼 걸면 빠지는 서비스가 생길 수 있음) |
| age | 비움 | 나이 |
| onapPsbltYn | 비움 | 온라인신청 가능 여부 (Y/N) |
| srchKeyCode / searchWrd | 비움 | 001 제목, 002 내용, 003 제목+내용 + 검색어 |
| orderBy | `popular` | popular 인기순, date 조회순 |

- 응답 항목: `servId` 서비스 ID, `servNm` 서비스명, `servDgst` 요약, `jurMnofNm` 소관부처(예: 보건복지부), `jurOrgNm` 소관조직(예: 기초의료보장과), `lifeArray`·`trgterIndvdlArray`·`intrsThemaArray` 생애주기·가구유형·관심주제(이름, 쉼표 구분), `sprtCycNm` 지원주기, `srvPvsnNm` 제공유형, `onapPsbltYn` 온라인신청 여부, `servDtlLink` 복지로 상세 링크(출처), `inqNum` 조회수, `svcfrstRegTs` 등록일, `rprsCtadr` 대표 문의처
- 주의: 지자체 API와 항목 이름이 다르다. 지자체는 `lifeNmArray`, 중앙부처는 `lifeArray`. 지자체는 `bizChrDeptNm`, 중앙부처는 `jurMnofNm`·`jurOrgNm`. 두 데이터를 합칠 때 공통 형식으로 바꿔 저장한다.
- `rprsCtadr`(대표 문의처)는 실제로는 전화번호가 그대로 온다(예: 129, 1355, 1600-3190). 상세를 못 받은 서비스는 이 번호를 문의처로 보여 준다.

**② 복지서비스 상세조회 `/NationalWelfaredetailedV001`**

| 요청변수 | 우리 값 | 설명 |
| --- | --- | --- |
| serviceKey | `.env`의 키 | 인증키 |
| callTp | `D` | **필수.** 상세는 D |
| servId | ①에서 받은 ID (예: WLF00001138) | 서비스ID |

- 응답 항목 (가이드 기준). ★ = 에이전트 답변 근거

| 항목 | 뜻 |
| --- | --- |
| servId / servNm / jurMnofNm | 서비스 ID / 서비스명 / 소관부처 |
| ★ wlfareInfoOutlCn | 서비스 개요 |
| ★ tgtrDtlCn | 지원 대상 상세 |
| ★ slctCritCn | 선정 기준 |
| ★ alwServCn | 지원 내용 |
| ★ applmetList | 신청 방법 (여러 개) |
| ★ inqplCtadrList | 문의처 (여러 개) |
| inqplHmpgReldList | 관련 홈페이지 (여러 개) |
| baslawList | 근거 법령 (여러 개) |
| lifeArray, intrsThemaArray, sprtCycNm, srvPvsnNm, rprsCtadr, crtrYr | 생애주기, 관심주제, 지원주기, 제공유형, 대표문의처, 기준연도 |

- 목록형 항목(`applmetList`, `inqplCtadrList`, `inqplHmpgReldList`, `baslawList`)의 하위 항목은 `servSeCode`(구분코드), `servSeDetailNm`(이름), `servSeDetailLink`(전화번호나 링크)다. 지자체 상세(`wlfareInfoReldNm`, `wlfareInfoReldCn`)와 이름이 다르다.
- 지원 대상 항목도 이름이 다르다: 지자체 `sprtTrgtCn`, 중앙부처 `tgtrDtlCn`.

- 조회 결과 (2026-12-17): `callTp=L&pageNo=1&numOfRows=100&lifeArray=006&orderBy=popular` → **노년 대상 130건** (1·2페이지 모두 저장, `samples/national_welfare_list_elderly.xml`, `..._p2.xml`). 청년·중장년과 함께 대상인 서비스도 섞여 있으므로, `lifeArray`가 "노년"만인 서비스와 `intrsThemaArray`에 "보호·돌봄"이 있는 서비스를 우선 추천한다.
- 시연 우선 서비스 (상세조회 대상):

| servId | 서비스명 | 이유 |
| --- | --- | --- |
| WLF00003191 | 노인맞춤돌봄서비스 | 시연 핵심. 활동량 급감 어르신 기본 추천 |
| WLF00001093 | 독거노인·장애인 응급안전안심서비스 | 고위험·넘어짐 의심 |
| WLF00005442 | 긴급돌봄 지원사업 | 고위험, 주 돌봄자 부재 |
| WLF00000072 | 에너지바우처 | 한파·폭염 특보 연계 |
| WLF00001164 | 기초연금 | 소득 지원 공백 확인 |
| WLF00003248 | 재가급여 | 장기요양 등급 어르신 방문 지원 |
| WLF00001177 | 장기요양 본인부담금 감경 | 재가급여와 함께 안내 |
| WLF00001155 | 노인일자리 및 사회활동 지원사업 | 활동량 회복, 사회 참여 |
| WLF00005004 | 치매검사비 지원 | 활동 패턴 변화 시 확인 |
| WLF00003252 | 노인보호전문기관 | 위기 상황 |
| WLF00006237 | 안부살핌 우편서비스 사업 | 사회적 고립가구 선제 발굴. 우리 서비스 취지와 가장 가까움 |
| WLF00006265 | 연탄쿠폰 | 한파 특보 연계 |

- 수집 계획 (한도 100건 기준):
  1. 목록: `lifeArray=006`, `numOfRows=100`으로 pageNo 1, 2 **2회** 호출해 노년 서비스 130건 전체를 캐시한다.
  2. 상세: 인기순 상위 또는 시연 시나리오에 쓰는 서비스(노인맞춤돌봄, 기초연금, 에너지바우처, 급식·도시락 관련 등) 위주로 **최대 80건**만 받아 캐시한다. 나머지는 목록 요약과 복지로 링크로 보여 준다.
  3. 에이전트는 캐시만 읽는다. 캐시에 상세가 없는 서비스는 "상세 확인 필요 + 복지로 링크"로 답한다.
- 응답 예시 파일: `samples/national_welfare_list_elderly.xml`, `samples/national_welfare_detail.xml`

### 2. 지자체복지서비스
- End Point: `https://apis.data.go.kr/B554287/LocalGovernmentWelfareInformations`
- 응답 형식: XML
- **일일 트래픽이 1,000건으로 다른 API(10,000건)보다 적다.** 목록·상세 결과는 반드시 캐시하고, 에이전트가 같은 서비스를 다시 부르지 않게 한다.
- 에이전트 도구 ① 서비스 검색, ② 서비스 상세에 쓴다.

**① 지자체복지서비스 목록조회 `/LcgvWelfarelist`**

| 요청변수 | 우리 값 | 설명 |
| --- | --- | --- |
| serviceKey | `.env`의 키 | 인증키 |
| pageNo / numOfRows | 1 / 100 | 페이지 |
| lifeArray | `006` (노년) | 생애주기. 여러 개는 쉼표로 (예: 005,006) |
| trgterIndvdlArray | 비움, 필요 시 `050`(저소득), `040`(장애인) | 가구상황 |
| intrsThemaArray | 비움 (걸면 결과가 0건이 되기 쉬움) | 관심주제 |
| age | 비움 또는 어르신 나이 (예: 78) | 나이 |
| ctpvNm | 서울특별시 | 시도명 (코드가 아니라 이름) |
| sggNm | 중구 | 시군구명 (이름) |
| srchKeyCode / searchWrd | 비움, 키워드 검색 시 `003` + 검색어 | 검색분류 + 검색어 (예: 003, 급식) |
| arrgOrd | `001` (최신순) | 정렬순서 |

- 응답 구조가 다른 API와 다르다: 바깥 태그 `<wantedList>`, 서비스 하나는 `<servList>`, 성공은 `resultCode 0` + `resultMessage SUCCESS`, 결과 없음은 `resultCode 40` + `NO DATA FOUND`.
- 응답 항목 (2026-12-17 확인):

| 항목 | 뜻 | 예시 |
| --- | --- | --- |
| servId | 서비스 ID (②의 입력값) | WLF00002518 |
| servNm | 서비스명 | 구립중림어르신데이케어센터 운영 |
| servDgst | 서비스 요약 | 노인성 질환 어르신의 주야간 보호 … |
| ctpvNm / sggNm | 시도 / 시군구 | 서울특별시 / 중구 |
| bizChrDeptNm | 담당 부서 | 서울특별시 중구 복지환경국 어르신장애인복지과 |
| aplyMtdNm | 신청 방법 | 방문, 전화 |
| srvPvsnNm | 제공 형태 | 프로그램/서비스(서비스), 현금지급, 기타 |
| sprtCycNm | 지원 주기 | 수시, 년, 1회성 |
| lifeNmArray / trgterIndvdlNmArray / intrsThemaNmArray | 생애주기 / 가구상황 / 관심주제 (이름) | 노년 / 장애인 / 신체건강 |
| servDtlLink | 복지로 상세 페이지 링크 | 에이전트 답변의 출처 링크로 쓴다 |
| inqNum | 조회수 | 2509 |
| lastModYmd | 최종 수정일 | 20260619 |

- 조회 결과 (2026-12-17): 노년 + 서울특별시 + 중구 → **4건**. 관심주제(120 보호·돌봄)까지 걸면 0건. 관심주제가 비어 있는 서비스가 있어서 관심주제로는 거르지 않는다.
- 수집 계획: 중구는 건수가 적으므로 `lifeArray` 없이 `ctpvNm=서울특별시`, `sggNm=중구` 전체를 받아 캐시하고, 서버에서 생애주기에 "노년"이 들어간 것을 우선 표시한다. 서울시 전체 사업은 `sggNm`을 비워서 따로 받는다. 부족한 부분은 1번 중앙부처복지서비스로 채운다.
- 미리보기 주의: 샘플값(송파구, 검색어 "국가", 나이 5 등)이 채워져 있다. 쓰지 않는 칸은 지운다.

**② 지자체복지서비스 상세조회 `/LcgvWelfaredetailed`**

| 요청변수 | 우리 값 | 설명 |
| --- | --- | --- |
| serviceKey | `.env`의 키 | 인증키 |
| servId | ①에서 받은 ID (예: WLF00001138) | 서비스ID |

- 응답 구조: 바깥 태그 `<wantedDtl>`, 성공은 `resultCode 0`. 목록과 달리 항목이 바로 아래에 온다.
- 응답 항목 (2026-12-17, WLF00002518 구립중림어르신데이케어센터로 확인). ★ = 에이전트 답변의 근거로 쓰는 항목

| 항목 | 뜻 | 예시 |
| --- | --- | --- |
| servId / servNm | 서비스 ID / 서비스명 | WLF00002518 / 구립중림어르신데이케어센터 운영 |
| ★ sprtTrgtCn | 지원 대상 | 장기요양등급 1~5등급, 인지지원등급 보유 어르신 |
| ★ slctCritCn | 선정 기준 | 장기요양등급 1~5등급, 인지지원등급 보유자 |
| ★ alwServCn | 지원 내용 | 위치, 운영시간, 제공 서비스 (줄바꿈 없이 붙어서 옴) |
| ★ aplyMtdCn | 신청 방법 상세 | 장기요양보험 신청 → 등급판정 → 시설 이용문의 … |
| aplyMtdNm | 신청 방법 요약 | 방문, 전화 |
| ★ inqplCtadrList | 문의처 (여러 개 가능) | `wlfareInfoReldNm` 중구 어르신장애인복지과, `wlfareInfoReldCn` 02-3396-5373 |
| baslawList | 근거 법령 | 노인복지법 |
| basfrmList | 서식·자료 | 신청서 파일 이름과 다운로드 링크 |
| enfcBgngYmd / enfcEndYmd | 시행 시작일 / 종료일 | 20180101 / 99991231 (종료일 없음) |
| bizChrDeptNm, ctpvNm, sggNm, servDgst, lifeNmArray, intrsThemaNmArray, sprtCycNm, srvPvsnNm, inqNum, lastModYmd | 목록조회와 같은 항목 | |

- 목록 항목 `inqplCtadrList`, `baslawList`, `basfrmList`는 0개 또는 여러 개가 올 수 있으니 항상 배열로 처리한다. 하위 항목은 `wlfareInfoDtlCd`(010 문의, 030 근거법령, 040 서식/자료), `wlfareInfoReldNm`(이름), `wlfareInfoReldCn`(전화번호나 링크, 없을 수 있음).
- `alwServCn`, `aplyMtdCn`처럼 긴 글은 줄바꿈이 빠진 채 온다. 화면에 보여 줄 때는 원문을 그대로 두고, 에이전트가 요약할 때도 원문 문장을 근거로 인용한다.
- 출처 표시: 상세조회 응답에는 링크가 없으므로 목록조회의 `servDtlLink`(복지로 상세 페이지)를 서비스 ID로 연결해 함께 저장한다.

**코드표** (참고문서 `지자체복지서비스_코드표v1.0.doc`)

| 구분 | 코드 |
| --- | --- |
| 생애주기 lifeArray | 001 영유아, 002 아동, 003 청소년, 004 청년, 005 중장년, **006 노년**, 007 임신·출산 |
| 가구상황 trgterIndvdlArray | 010 다문화·탈북민, 020 다자녀, 030 보훈대상자, 040 장애인, 050 저소득, 060 한부모·조손 |
| 관심주제 intrsThemaArray | 010 신체건강, 020 정신건강, 030 생활지원, 040 주거, 050 일자리, 060 문화·여가, 070 안전·위기, 080 임신·출산, 090 보육, 100 교육, 110 입양·위탁, 120 보호·돌봄, 130 서민금융, 140 법률 |
| 서비스구분 wlfareInfoDtlCd | 010 문의, 020 사이트, 030 근거법령, 040 서식/자료 |
| 검색분류 srchKeyCode | 001 서비스명, 002 서비스내용, 003 서비스명+서비스내용 |
| 정렬순서 arrgOrd | 001 최신순, 002 인기순 |

- 어르신 상태 → 관심주제 매핑(안): 활동량 급감 → 120 보호·돌봄, 030 생활지원 / 보행 불안정 → 010 신체건강 / 고위험 → 070 안전·위기 / 경로식당 이용 곤란 → 검색어 "급식" "도시락"
- 응답 예시 파일: `samples/local_welfare_list_junggu.xml`, `samples/local_welfare_detail.xml`

### 3. 사회서비스 제공기관 정보 검색_GW
- End Point: `https://apis.data.go.kr/B554287/provider`
- 응답 형식: XML

**사회서비스 제공기관 목록 조회 `/providerList`**: 사업구분과 기관명으로 제공기관을 찾는다.

| 요청변수 | 필수 | 우리 값 | 설명 |
| --- | --- | --- | --- |
| serviceKey | 필수 | `.env`의 키 | 인증키 |
| pageNo / numOfRows | 선택 | 1 / 100 | 페이지 |
| serviceTypeName | 선택 | 노인돌봄종합서비스 등 | 사업구분**명** (코드가 아니라 이름. 4번 표의 사업구분명을 그대로 넣는다. 샘플값 "지역"처럼 일부만 넣어도 검색되는지 확인 필요) |
| providerName | 선택 | 비움 | 제공기관명 (샘플값 "울산광역시"는 기관명 검색 예시) |

- 상세기능은 `/providerList` 하나뿐이다. 요청변수에 시도·시군구 코드가 없다.
- 응답 항목 (2026-12-17 미리보기로 확인):

| 항목 | 뜻 | 우리 서비스 |
| --- | --- | --- |
| providerId | 제공기관 ID | 중복 제거 기준 |
| providerName | 제공기관명 | 추천 카드 |
| serviceTypeName | 사업구분명 (예: 일상돌봄서비스) | 사업 필터 |
| serviceName | 세부 서비스명 (예: 기본 서비스 A형(36시간)) | 추천 카드 |
| sidoName / signguName | 시도명 / 시군구명 (예: 서울특별시 / 서울특별시 중구) | **지역 필터** |
| address + addressDetail | 주소 | 카카오 좌표 변환, 화면 표시 |
| loadAddress + loadAddressDetail, loadZip | 도로명 주소 (비어 있는 경우 있음) | 보조 |
| telNumber | 전화번호 | 연락처 (일부는 000-0000 같은 임시값) |
| ownerName, email, zip | 대표자, 이메일, 우편번호 | 사용 안 함 |

- 주의할 점
  - **전국 데이터가 약 16만 건**(totalCount 159,950)이다. 지역 조건이 없어서 전부 받을 수 없다. `serviceTypeName`으로 노인 관련 사업만 좁힌 뒤, 응답의 `signguName == "서울특별시 중구"`로 거른다.
  - 같은 기관이 서비스마다 한 줄씩 나온다(행 = 기관 × 서비스). `providerId`로 묶어서 기관 하나에 서비스 목록을 붙인다.
  - 지역이음바우처 가맹 편의점처럼 돌봄과 무관한 기관이 많다. 사업구분 필터가 꼭 필요하다.
- **필터가 걸리지 않는다** (2026-12-17 확인): `serviceTypeName=노인돌봄종합서비스`로 미리보기해도 전체 159,950건이 여러 사업구분 섞여서 그대로 나왔다. 미리보기만의 문제일 수 있으니 현장에서 코드로 한 번 더 확인하되(값 URL 인코딩), 안 걸린다고 보고 계획한다.
- 수집 계획 (필터 없음 기준):
  1. 현장 시작 직후 `numOfRows`를 크게(1000부터 시도, 안 되면 100) 잡고 전체 페이지를 한 번 받는다. 1000건씩이면 약 160회 호출로 하루 트래픽 10,000건 안에 들어간다.
  2. `sidoName == "서울특별시"`이고 `signguName == "서울특별시 중구"`인 행만 남긴다.
  3. `serviceTypeName`이 ★ 사업구분(노인돌봄종합서비스, 일상돌봄서비스, 가사간병방문지원, 긴급돌봄지원, 지역사회서비스투자, 에너지바우처)인 행만 남긴다. 지역사회서비스투자는 아동 서비스도 섞여 있으니 `serviceName`에 "노인", "실버", "어르신", "돌봄"이 들어간 것만 남긴다.
  4. `providerId`로 묶어 기관 하나에 서비스 목록을 붙이고 `data/cache/providers_junggu.json`으로 저장해 저장소에 커밋한다(아래 "서버·저장 기준" 참고). 이후에는 캐시만 읽는다.
  5. 16만 건 원본은 저장소에 올리지 않는다. 중구로 거른 결과만 올린다.
- `numOfRows=1000` 정상 동작 확인 (2026-12-17). 전체 약 160회 호출로 수집한다.
- 응답 예시 파일: `samples/provider_list_all.xml` (필터 없음), `samples/provider_list_elderly.xml` (노인돌봄종합서비스)

### 4. 사회서비스 공통코드 조회_GW
- End Point: `https://apis.data.go.kr/B554287/common` (예: `.../common/sido`, `.../common/signgu?sido=001`, `.../common/serviceType`)
- 용도: 3번 제공기관 정보 검색 GW에 넣을 **시도·시군구·사업구분 코드**를 확인한다. 현장 시작 전에 한 번만 조회해서 값을 이 문서에 적어 두면, 현장에서는 이 API를 다시 부를 필요가 없다.
- 이 코드는 행정표준 법정동코드(예: 1114000000)와 다른 자체 코드다(시도 샘플값 `008`). 5번 사회복지시설 API의 `jrsdSggCd`와 섞어 쓰지 않는다.

| 상세기능 | 경로 | 요청변수 | 받는 것 |
| --- | --- | --- | --- |
| 시도코드 조회 | `/sido` | serviceKey | 시도 코드 목록 → 서울 코드 확인 |
| 시군구코드 조회 | `/signgu` | serviceKey, `sido`(시도코드, 예: 008) | 해당 시도의 시군구 코드 → 중구 코드 확인 |
| 사업구분 코드 조회 | `/serviceType` | serviceKey | 사회서비스 사업구분 코드 목록 → 노인 관련 사업 코드 확인 |

- 확인한 값 (2026-12-17 미리보기로 확인):
  - 시도코드: 서울 `001` (참고: 샘플값 `008`은 경기도)
  - 시군구코드: 서울특별시 중구 `3010000` (참고: 종로구 `3000000`, 중랑구 `3060000`)
  - 응답 항목 이름: 시군구는 `signguCode`·`signguName`, 사업구분은 `serviceTypeCode`·`serviceTypeName`

**사업구분 코드 전체** (★ = 어르신 돌봄 매칭에 우선 쓰는 코드)

| 코드 | 사업구분명 | 우리 서비스 |
| --- | --- | --- |
| 1000 | 노인돌봄종합서비스 | ★ 어르신 돌봄 |
| 5000 | 일상돌봄서비스 | ★ 일상 지원 |
| 6000 | 가사간병방문지원 | ★ 거동 불편 시 방문 지원 |
| EC01 | 긴급돌봄지원 | ★ 고위험 판정 시 |
| 4000 | 지역사회서비스투자 | ★ 지역 사회서비스 전반 |
| TI01 | 에너지바우처 | ★ 한파·폭염 특보와 연계 |
| GH01 | 물품지원 | 보조 |
| 2000 | 장애인활동보조 | 확장(장애인) |
| HW01 | 장애인활동지원 | 확장(장애인) |
| HW02 | 시범 통합바우처지원조정사업 | 확장 |
| HW03 | 장애인개인예산제 | 확장(장애인) |
| BD01 | 발달장애인지원 | 확장(장애인) |
| 8000 | 장애아동가족지원 | 확장(아동) |
| 3000 | 산모신생아건강관리지원 | 해당 없음 |
| 7000 | 임신지원 | 해당 없음 |
| FE01 | 첫만남이용권 | 해당 없음 |
| GE01 | 여성청소년 생리용품지원 | 해당 없음 |
| CM01 | 지역이음바우처 | 보조 |
| MT01 | 정신건강 심리상담 바우처 | 보조 |
- 응답 예시 파일: `samples/code_sido.xml`, `samples/code_signgu_seoul.xml`, `samples/code_servicetype.xml`

### 5. 사회복지시설정보서비스 현황
- End Point: `https://apis.data.go.kr/B554287/sclWlfrFcltInfoInqirService1`
- 상세기능 6개 중 **2개만** 쓴다. 나머지(통신요금감면대상, 행사정보, 구인정보, 시설종류코드)는 쓰지 않는다.
- 응답 형식: XML. 정상 응답은 `resultCode 00`.

**① 시설 목록정보 조회 `getFcltListInfoInqire2`**: 지역의 시설 목록과 시설코드를 받는다. (포털 기준 기능 이름 끝에 `2`가 붙은 버전을 쓴다. 가이드 문서의 `2` 없는 이름은 이전 버전)

| 요청변수 | 필수 | 우리 값 | 설명 |
| --- | --- | --- | --- |
| serviceKey | 필수 | `.env`의 키 | 인증키 |
| pageNo / numOfRows | 선택 | 1 / 100 | 페이지 |
| jrsdSggCd | 선택 | `1114000000` (서울특별시 중구) | 소관 시군구 법정동코드 10자리 |
| jrsdSggNm | 선택 | 서울특별시 중구 | 시군구명 (코드 대신 써도 됨) |
| fcltKindNm | 선택 | 노인 관련 시설명 | 시설종류명. 응답을 받은 뒤 서버에서 "노인"이 들어간 종류만 걸러도 된다 |

- 응답 항목: `fcltCd` 시설코드, `fcltNm` 시설명, `fcltKindCd`·`fcltKindNm` 시설종류(예: 010201 노인의료복지시설), `jrsdSggCd`·`jrsdSggNm` 시군구, `rprsNm` 대표자명(가림 처리됨), `srvInstId` 서비스기관ID
- 조회 결과 (2026-12-17): `jrsdSggCd=1114000000`만 넣고 나머지 칸을 비우면 **중구 시설 79건** (한 페이지에 다 들어옴). 정상 코드 `00`.
- 노인 시설만 남기는 기준: `fcltKindCd`가 `01`로 시작 (0101 노인주거, 0102 노인의료, 0103 노인여가, 0104 재가노인, 0107 노인일자리지원기관). 그 밖에 사회복지관(`060101`: 신당·유락·중림종합사회복지관)도 어르신 연계처로 포함한다. 다함께돌봄센터(0202), 아동(0201) 등은 제외.
- 일부 시설은 `fcltCd`가 비어 있다(예: 재가복지센터 다수). 이런 시설은 ② 기본정보(주소·전화)를 시설코드로 조회할 수 없으므로 `fcltNm`으로 조회하거나 목록에만 보여 준다.
- 주소·전화번호는 이 응답에 없다. ②로 따로 조회한다.

**② 시설별 기본정보 조회 `getFcltByBassInfoInqire2`**: 시설코드로 주소·연락처를 받는다.

| 요청변수 | 필수 | 우리 값 | 설명 |
| --- | --- | --- | --- |
| serviceKey | 필수 | `.env`의 키 | 인증키 |
| fcltCd | 선택 | ①에서 받은 시설코드 | 시설코드 (예: A0001) |
| jrsdSggCd | 선택 | `1114000000` | 시군구 코드로 한꺼번에 조회할 수도 있음 |

- 응답 항목: `fcltNm` 시설명, `fcltAddr`·`fcltDtl_1Addr` 주소, `fcltZipcd` 우편번호, `fcltTelNo` 전화번호, `homepageAddr` 홈페이지, `fcltKindCd` 시설종류코드, `cprNm` 법인명
- **위도·경도가 없다.** 지도에 찍을 때 `fcltAddr`를 카카오 주소 검색으로 그때그때 좌표 변환한다. 카카오 정책상 로컬 API 결과(좌표)는 저장해서 쓰면 안 되므로 캐시에 넣지 않는다. 화면에서 카카오 지도 JavaScript SDK의 주소-좌표 변환(Geocoder)을 쓰는 방식이 가장 간단하다.

- 처리 순서: ① 중구 시설 목록 → 노인 시설만 남김 → ② 시설별 주소·전화 → 캐시 저장 (현장 시작 직후 한 번만 실행). 좌표는 화면에서 표시할 때 카카오로 변환.
- 미리보기 주의: 입력칸에 샘플값(서울꽃동네신내노인요양원, A0001, 중랑구 등)이 미리 채워져 있다. 쓰지 않는 칸은 **전부 지워야** 한다. 남겨 두면 조건이 모두 AND로 걸려 `resultCode 40, NO DATA FOUND`가 나온다. 40은 "결과 없음"이다.
- 가이드 문서에서 줄이 그어진 항목(`fcltBldgMngtNo` 건물관리번호, `cfbNm` 업종명 등)은 폐지된 항목이라 쓰지 않는다.
- 응답 예시 파일: `samples/facility_list_junggu.xml` (저장 완료), `samples/facility_basic_*.xml` (미확인)

### 6. 전국무료급식소 표준데이터
- 요청주소: `https://api.data.go.kr/openapi/tn_pubr_public_free_mlsv_api`
- 응답 형식: XML (`type=json`도 가능). 정상 코드 `00`.
- 전국 **1,281건** (2026-12-17). 100건씩 13페이지면 전부 받는다.

| 요청변수 | 우리 값 | 설명 |
| --- | --- | --- |
| serviceKey | `.env`의 키 | 인증키 |
| pageNo / numOfRows | 1 / 100 | 페이지 |
| type | xml 또는 json | 응답 형식 |
| insttNm | 서울특별시 중구 | 제공기관명. **필터 동작 확인** (2026-12-17) |
| insttCode | 3010000 | 제공기관코드. 공통코드 API의 시군구코드와 같은 체계 (중구 3010000, 광진구 3040000 확인) |
| 그 밖의 칸 | 비움 | fcltyNm, rdnmadr, mlsvTrget, latitude 등 응답 항목 이름으로 필터 가능 |

- 응답 항목 (2026-12-17 확인):

| 항목 | 뜻 | 예시 |
| --- | --- | --- |
| fcltyNm | 시설명 | 광진노인종합복지관 |
| rdnmadr / lnmadr | 도로명 / 지번 주소 | 서울특별시 광진구 군자로 88 |
| operInstitutionNm | 운영기관 | 광진노인종합복지관 |
| phoneNumber | 전화번호 (빈 값 있음) | 02-466-6242 |
| mlsvPlace | 급식 장소 | 광진노인종합복지관 식당 |
| mlsvTrget | 급식 대상 | 국민기초생활수급자, 만 60세 이상 저소득 어르신 |
| mlsvTime | 급식 시간 | 중식(11:30~13:00) |
| mlsvDate | 급식 요일 | 월+화+수+목+금 (형식이 기관마다 다름: "주 2회(화, 목)" 등) |
| operOpenDate / operCloseDate | 운영 시작 / 종료일 (빈 값 있음) | 2026-12-31 |
| latitude / longitude | 위도 / 경도 (빈 값 있음) | 37.551093 / 127.0715961 |
| referenceDate | 데이터 기준일 | 2026-08-18 |
| insttCode / insttNm | 제공기관 코드 / 이름 | 3040000 / 서울특별시 광진구 |

- 처리 기준
  - 위도·경도가 있으므로 카카오 변환 없이 지도에 바로 찍는다. 빈 값인 곳은 목록에만 보여 준다.
  - `operCloseDate`가 오늘보다 이전이면 운영 종료로 보고 제외한다.
  - `mlsvTrget`에 "아동"이 들어간 곳(결식아동 급식)은 제외한다.
  - **중구 결과는 1건뿐이고 쓸 수 없다** (2026-12-17 확인): 참좋은친구들, 대상 노숙인, 운영종료 2024-07-26, 위경도 없음.
  - 그래서 전국 1,281건을 받아 `insttNm`이 "서울특별시"로 시작하는 것만 캐시하고, 어르신 좌표 기준 거리순으로 가까운 급식소(종로·용산·성동 등 인접 구 포함)를 보여 준다. 화면과 에이전트 답변에 "중구에는 등록된 무료급식소가 없어 인근 구 급식소를 안내" 문구를 넣는다.
  - 중구 안의 식사 연계처는 5번 사회복지시설의 노인복지관·종합사회복지관(약수노인복지관, 신당·유락·중림종합사회복지관)으로 보완한다. 경로식당 운영 여부는 "확인 필요"로 표시한다.
- 응답 예시 파일: `samples/free_meal_sample.xml` (전국 1페이지), `samples/free_meal_junggu.xml` (중구 1건), `samples/free_meal_all.csv` (전국 1,281건, 그 중 서울 167건). CSV는 **cp949(EUC-KR) 인코딩**이라 `pd.read_csv(..., encoding='cp949')`로 읽는다. 열 이름은 한글(시설명, 소재지도로명주소, 위도, 경도, 제공기관명 등)이다. API가 막히면 이 CSV로 대신한다.

### 7. 기상특보 조회서비스
- End Point: `https://apis.data.go.kr/1360000/WthrWrnInfoService`
- 상세기능 10개 중 **특보코드조회 `getPwnCd` 하나만** 쓴다. 특보구역 하나를 지정해 그 구역에 내려진 한파·폭염 특보를 조회하는 기능이다.
- 요청주소: `https://apis.data.go.kr/1360000/WthrWrnInfoService/getPwnCd`

| 요청변수 | 필수 | 우리 값 | 설명 |
| --- | --- | --- | --- |
| serviceKey | 필수 | `.env`의 키 | 인증키 |
| pageNo | 필수 | 1 | 페이지 번호 |
| numOfRows | 필수 | 50 | 한 페이지 결과 수 |
| dataType | 선택 | JSON | XML 또는 JSON (기본 XML) |
| fromTmFc | 선택 | 오늘-6일 (YYYYMMDD) | 발표시각 시작. **오늘 기준 6일 전까지만 조회됨** |
| toTmFc | 선택 | 오늘 (YYYYMMDD) | 발표시각 끝 |
| areaCode | 선택 | `L1100400` 서울서북권 | 특보구역코드. 서울 전체는 `L1100000` |
| warningType | 선택 | 3(한파), 12(폭염) | 특보종류 |
| stnId | 선택 | 비움 (넣는다면 108) | 지점코드. 108은 서울. areaCode로 구역을 지정하므로 보통 비워 둔다 |

- 서울 특보구역코드: 서울 `L1100000`, 서울동남권 `L1100100`, 서울동북권 `L1100200`, 서울서남권 `L1100300`, 서울서북권 `L1100400` (가이드 별첨 엑셀 기준). 중구는 서북권으로 보이는데, 확실하지 않으면 서울 전체 `L1100000`으로 조회한다.
- 응답 항목: `tmFc` 발표시각, `areaCode`·`areaName` 구역, `warnVar` 특보종류(3 한파, 12 폭염), `warnStress` 강도(0 주의보, 1 경보), `command` 발표코드(1 발표, 2 해제, 3 연장, 6 정정, 7 변경발표, 8 변경해제), `startTime` 발효시각, `endTime` 해제시각, `cancel`(1이면 취소된 특보)
- 점수 반영 규칙(안): 가장 최근 기록이 발표·연장·변경발표이고 `cancel=0`이면 특보 중으로 본다. 경보면 환경 위험 1, 주의보면 0.5.
- 주의: 가이드 예시 URL에는 `warninType`으로 오타가 있다. 요청변수 이름은 `warningType`이다. 샘플 날짜(2017년)를 그대로 넣으면 `resultCode 99, 최대 조회 기간은 오늘 기준으로 6일 전까지` 오류가 난다.
- 특보가 없으면 `resultCode 03, NO_DATA`와 빈 `items`가 온다. 오류가 아니라 "특보 없음"(환경 위험 0)으로 처리한다. (2026-12-17 서울·한파 조회로 확인)
- 응답 예시 파일: `samples/weather_warning_empty.xml`(특보 없음), `samples/weather_warning_sample.xml`(특보 있음)

### 8. 자원정보서비스 현황 (민간자원·후원·봉사)

- 계획서 5차 수정본 5-2 표와 4-1, 에이전트 도구 ③의 "민간 자원". (데이터 번호 15001839, 12/17 승인)
- End Point(포털): `https://apis.data.go.kr/B554287/resrceInfoInqireService2` ← 끝에 **2**. 가이드 v1.6 예시는 2가 없으니 포털 미리보기 주소를 기준으로 한다.
- 형식: XML. 상태: **작동 확인 (12/18)**. 정상 응답은 resultCode `00`, resultMsg `SUCCESS`, 목록은 `body/items/item`.

| 기능 | 오퍼레이션 | 필수 요청값 | 응답 필드 |
| --- | --- | --- | --- |
| 민간자원 정보 조회 | `/getPrvateResrcInfoInqire2` (실제 호출 확인) | serviceKey, pageNo, numOfRows, **jrsdSggCd** | fcltNm(시설명), svcCd·svcNm(서비스코드·명), sidoNm, sggNm |
| 민간자원별 제공서비스정보 조회 | `/getPrvateResrcByProvdServiceInfoInqire2` (이름 추정, 미확인) | 위와 같음 | 위 + rprsNm(대표자), estbDe(설립일), homepageAddr |

- `jrsdSggCd`는 **사회복지시설정보(5번)와 같은 10자리 시군구 법정동코드**다. 서울 중구 = `1114000000` (가이드 예시 1126000000 = 중랑구).
- 응답에 **주소·좌표·연락처가 없다.** 시설명(fcltNm)으로 5번 사회복지시설 목록과 이어 붙여 주소·전화를 가져오고, 거리는 그 주소로 잰다. 이름이 안 맞으면 "위치 미확인"으로 둔다.
- **확인 결과 (12/18)**
  - 중구 `1114000000`: **1건** — 서울특별시 중구 5호점 우리동네키움센터 / 상시돌봄 (초등 돌봄)
  - 성동구 `1120000000`: **17건** — 우리동네키움센터(아동 돌봄) 11건, 성수종합사회복지관 아동 치료(놀이·언어·미술·감각통합·인지) 6건
  - **노인 대상 민간 자원은 0건.** 등록 자료가 아동 돌봄 위주다.
- 저장: `data/samples/resource_list_junggu.xml`, `resource_list_seongdong.xml` → 캐시 `data/cache/resources_junggu.json`
- **쓰는 방법 (결정안)**: 도구 ③은 이 API를 실제로 읽되, 서비스명·시설명에 아동 키워드(키움센터, 아이, 아동, 초등, 놀이치료, 언어치료, 감각통합)가 있으면 어르신 대상에서 제외한다. 남는 게 없으면 결과 대신 **"시범 지역에 등록된 어르신 대상 민간 자원 없음 (전체 1건 중 아동 돌봄 1건)"**을 돌려준다.
- 이 결과를 복지사 화면의 **복지 자원 공백**으로 보여 준다(가점 아이디어). 발표 문구: "민간 자원 API를 연동해 보니 중구 등록 자원은 아동 돌봄 1건뿐이었고, 어르신 민간 자원은 비어 있었다 — 발굴 이후 연계할 민간 자원 등록이 함께 필요하다." 

## 카카오 지도·로컬 API (좌표 변환, 지도 표시)

공공데이터는 아니지만 지도 화면에 필요하다. 키는 `.env`에 `KAKAO_REST_API_KEY`(서버, 주소 검색), `KAKAO_JS_KEY`(화면, 지도)로 넣는다.

- 주소 → 좌표: `GET https://dapi.kakao.com/v2/local/search/address.json?query=주소`, 헤더 `Authorization: KakaoAK {REST_API_KEY}`. 응답의 `x`가 경도, `y`가 위도.
- 앱 관리 페이지에서 [카카오맵] > [사용 설정] 상태를 ON으로 해야 한다. 안 하면 `disabled OPEN_MAP_AND_LOCAL service` 오류가 난다.
- 지도(JavaScript SDK)를 쓰려면 JavaScript 키에 사이트 도메인을 등록한다: `http://localhost:3000`(개발), 배포 주소(현장에서 추가).
- 정책: 로컬 API 결과는 실시간 호출로만 쓰고 별도로 저장하지 않는다. 무료 쿼터는 개발자 계정당 처음 카카오맵을 켠 앱 하나에만 준다.

## 서버·저장 기준 (사업수행계획서 5차 수정본 반영)

### 공공데이터 캐시는 저장소에 둔다

Render 무료 서버는 재시작하면 디스크가 지워진다. 서버 실행 중에 API를 불러 디스크에 저장하는 방식은 잠들었다 깨는 순간 캐시가 사라진다. 그래서 캐시는 **수집 스크립트로 한 번 만들어 GitHub 저장소에 커밋**하고, 서버는 시작할 때 저장소의 JSON을 읽는다.

```
data/
  cache/                       # 저장소에 커밋 (공공데이터라 올려도 됨)
    national_welfare.json      # 중앙부처 노년 130건 + 상세(최대 80건)
    local_welfare_junggu.json  # 지자체 중구·서울 목록 + 상세
    providers_junggu.json      # 제공기관 중구 (providerId로 묶음)
    facilities_junggu.json     # 사회복지시설 중구 (주소·전화)
    free_meal_seoul.json       # 무료급식소 서울 전체 (중구는 운영 중인 곳 없음, 위경도 포함)
    common_codes.json          # 시도·시군구·사업구분 코드
    resources_junggu.json      # 민간 자원 (8번, 신청·확인되면)
  samples/                     # 사전 저장한 원본 응답 xml (장애 대비)
scripts/
  build_cache.py               # 현장 시작 직후 1회 실행 → data/cache 생성 → 커밋
```

- 기상특보만 예외로 실시간 조회한다(하루 10,000건, 짧은 시간 캐시는 메모리에만).
- 카카오 좌표는 정책상 저장하지 않는다. 화면에서 카카오 지도 Geocoder로 그때그때 변환한다.
- 모든 캐시 항목에 `source`(데이터명), `collected_at`(수집일)을 붙인다. 계획서 5-2의 "갱신일이 없으면 수집일 기준"을 지키기 위해서다.

### 중앙부처·지자체 복지서비스 공통 형식

두 API의 필드 이름이 달라서 캐시에 넣을 때 하나의 형식으로 바꾼다. 에이전트 도구는 이 형식만 본다.

| 공통 필드 | 중앙부처 | 지자체 |
| --- | --- | --- |
| id | servId | servId |
| name | servNm | servNm |
| summary | servDgst | servDgst |
| level | "중앙" | "지자체" |
| org | jurMnofNm + jurOrgNm | bizChrDeptNm |
| region | "전국" | ctpvNm + sggNm |
| life | lifeArray | lifeNmArray |
| themes | intrsThemaArray | intrsThemaNmArray |
| target | tgtrDtlCn (상세) | sprtTrgtCn (상세) |
| criteria | slctCritCn (상세) | slctCritCn (상세) |
| benefit | alwServCn (상세) | alwServCn (상세) |
| apply | applmetList (상세) | aplyMtdCn (상세) |
| contacts | inqplCtadrList → servSeDetailNm, servSeDetailLink / 없으면 rprsCtadr | inqplCtadrList → wlfareInfoReldNm, wlfareInfoReldCn |
| link | servDtlLink | servDtlLink (목록에서) |
| has_detail | 상세를 받았으면 true | 상세를 받았으면 true |

### 데이터베이스 (PostgreSQL)

- 계획서 2-6 기준 Render Postgres 또는 Supabase. 현장 전에 계정을 만들어 둔다.
- DB에는 바뀌는 데이터만 둔다: 사용자, 보행 기록, 안부 확인 건(케이스), 보호자 응답, 상담 이력, **조회·수정 이력**.
- 조회·수정 이력(계획서 5차 6-2 추가): 복지사·보호자가 대상자 정보를 열람하거나 고칠 때마다 한 줄 남긴다.
  `access_log(id, at, user_id, role, action[view|update], senior_pid, target[profile|walk|case|consult], ip)`
- 가명 ID: 어르신 식별자는 `HMAC-SHA256(PSEUDO_KEY, 내부 ID)` 앞 16자로 만든 `senior_pid`를 쓰고, 에이전트·로그·화면 URL에는 이 값만 보낸다.
- 비밀번호는 bcrypt 해시로 저장한다. 장치 토큰은 DB에 원문 대신 SHA-256 해시를 둔다.
- 공공데이터 캐시는 DB가 아니라 저장소 JSON에 둔다(위 기준). 필요하면 서버 시작 시 DB로 읽어 들인다.
- 연결 문자열은 `.env`의 `DATABASE_URL`에 넣는다.

### 슬리퍼 데이터 수신 (계획서 5차 기준, 담당 확정 필요)

슬리퍼 구성(5차): 한 발에 ESP32-C3 Super Mini 1개, MPU-6050 1개, FSR402 2개(**뒤꿈치, 엄지 쪽 발볼**). 2.4GHz 휴대폰 핫스팟으로 Wi-Fi 전송.
초당 50회 읽은 값을 매번 따로 보내면 핫스팟과 무료 서버가 버티지 못한다. **1초 단위로 묶어** 보낸다. 보드는 엣지 처리 결과(딛음·앞꿈치 이동·발 떼기, 1분 걸음 수, 정지 지속 시간, 1차 이상 신호)도 함께 보낸다.

- 경로(안): `POST /api/ingest/slipper`
- 헤더: `X-Device-Token: {장치 토큰}` (계획서 6-2의 장치 토큰 접근 제한)
- 본문(안):

```json
{
  "device_id": "slipper-01",
  "side": "L",
  "fw": "0.1.0",
  "hz": 50,
  "seq": 1532,
  "t0": 1766050000000,
  "samples": [[0, 812, 120, -16000, 200, 30, -12, 5, 3], "..."],
  "events": [{"t": 240, "type": "heel_strike"}, {"t": 410, "type": "toe_shift"}, {"t": 690, "type": "toe_off"}],
  "edge": {"steps_1min": 42, "still_sec": 0, "alert": null}
}
```

  - `samples` 한 줄: [t0 기준 ms, 뒤꿈치 FSR, 발볼 FSR, ax, ay, az, gx, gy, gz] (FSR은 ADC 원값 0~4095, 상대값)
  - `seq`: 묶음 번호(계획서 5-2). 빠진 번호로 전송 누락을 센다.
  - `events`: 보드가 검출한 딛음(heel_strike), 앞꿈치 이동(toe_shift), 발 떼기(toe_off). 뒤꿈치→앞꿈치 시간 계산에 쓴다.
  - `edge`: 1분마다 채우고 나머지 묶음에서는 생략 가능. `alert`는 착용 중 오래 정지하면 `"still_too_long"`.
  - 서버가 계산하는 값: 걸음 시간 변동계수, 좌우 접지 시간 차이, 뒤꿈치→앞꿈치 시간(보행 안정성 20점), 좌우 하중 비율(참고값, FSR 최대치에 닿으면 숨김).
- 서버는 원본을 짧게 보관하고, 걸음 수·딛음 시각 같은 요약만 보행 기록 테이블에 저장한다.
- 계획서 5-2 기준으로 장치 ID, 좌우, 펌웨어 버전, 샘플링 주기, 묶음 번호를 기록에 남긴다.
- 담당: 계획서 3-2에서 오병찬이 "서버 전송과 수신 점검"을 맡는다. 서버 쪽 `POST /api/ingest/slipper`를 누가 만들지는 현장 전에 병찬과 정한다. 23:00 수신 점검에서 실패하면 공개 인솔 기록 재생 입력으로 바꾼다(2-7).

### 배포·시연

- 화면(React 빌드)과 서버를 같은 Render 주소에서 제공한다. 배포 후 그 주소 하나를 카카오 JavaScript 키 도메인에 추가한다.
- 무료 Render는 잠들었다 깨는 데 30초~1분 걸린다. **발표 순서 10분 전에 접속해 서버를 깨워 둔다.**
- `.env`에 `DATABASE_URL`, `DEVICE_TOKEN`, `PSEUDO_KEY`를 추가로 둔다.

## 현장에서 API가 안 될 때

`samples/` 폴더의 응답 예시 파일을 캐시처럼 읽어 시연을 이어 간다. 발표에서는 "실제 API 연동, 현장 장애 시 저장된 응답 사용"으로 설명한다.
