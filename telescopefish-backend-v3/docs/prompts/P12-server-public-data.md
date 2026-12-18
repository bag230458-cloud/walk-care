# P12. 서버: 공공데이터 수집과 캐시 조회

## 1. 너의 역할과 이번 작업

너는 공공 API 연동과 캐시 설계에 익숙한 백엔드 개발자다. 한국사회보장정보원·행정안전부·기상청의 공공데이터를 받아 DB에 저장하고, 화면과 AI 추천은 **저장한 자료만** 읽게 한다.

공공 API는 하루 호출 한도가 작고(중앙부처 복지서비스는 목록·상세 각 100건), 시연 중에 인증 오류나 지연이 날 수 있다. 그래서 이번 작업에서 중요한 것은 세 가지다.

1. 인터넷과 인증키가 없어도 저장해 둔 응답(`cache: "sample"`)으로 모든 조회가 돈다.
2. 원문을 바꾸지 않는다. 지원 대상·선정 기준·신청 방법 문장은 받은 글자 그대로 저장하고 돌려준다.
3. 인증키가 로그, 오류 응답, 저장 파일 어디에도 나오지 않는다.

## 2. 먼저 읽을 파일

1. `docs/tasks/README.md`의 "서버 공통 약속"
2. `docs/tasks/05-public-data.md`
3. `docs/api-db-spec.md`의 "캐시 조회 경로"와 그 아래 "캐시 응답 형식", "공공데이터·에이전트" 테이블
4. `docs/service-matching.md`의 "확인한 자료"와 "남은 일"
5. `data/service-matching.json` (먼저 상세를 받아야 할 서비스 ID가 들어 있다)
6. `data/samples/**` (사람이 미리 받아 둔 원본 응답)과 `data/build_samples.py` (그 파일을 읽은 예)
7. `server/app/core/**`, `server/migrations/001_init.sql`의 `welfare_services`, `places`, `weather_alerts`, `cache_status`

저장소 루트의 PDF와 HWP 파일은 열지 않는다. `.env` 파일은 열지 않는다.

## 3. 수정할 수 있는 파일

- `server/app/welfare/**` (`config.py`, `fetch.py`, `parse.py`, `service.py`, `router.py`, `jobs.py`)
- `server/tests/test_welfare.py`
- `data/samples/**`

필요한 컬럼(`places.extra`)과 테이블(`cache_status`)은 `server/migrations/001_init.sql`에 이미 있다. 없거나 컬럼이 더 필요하면, 또는 다른 모듈을 고쳐야 하면 멈추고 알린다.

## 4. 원천과 요청

인증키는 환경변수 `DATA_GO_KR_KEY`(디코딩된 키)에서 읽는다. `httpx`의 `params`로 넘기고 URL 문자열에 직접 붙이지 않는다. **값이 빈 요청변수는 보내지 않는다.** 빈 값을 보내면 `resultCode 10`이 난다.

| 원천 (`source` 값) | 요청 | 저장 위치 | 저장할 범위 |
| --- | --- | --- | --- |
| `central` 중앙부처복지서비스 | `https://apis.data.go.kr/B554287/NationalWelfareInformationsV001/NationalWelfarelistV001` `callTp=L, pageNo=1·2, numOfRows=100, lifeArray=006, orderBy=popular` / 상세 `.../NationalWelfaredetailedV001` `callTp=D, servId` | `welfare_services` | 목록 전체(약 130건). 상세는 아래 '상세를 받을 서비스'만 |
| `local` 지자체복지서비스 | `.../LocalGovernmentWelfareInformations/LcgvWelfarelist` `pageNo, numOfRows=100, lifeArray=006, ctpvNm=서울특별시, sggNm=중구` / 상세 `.../LcgvWelfaredetailed` `servId` | `welfare_services` | 중구 목록 전체와 그 상세 |
| `provider` 사회서비스 제공기관 | `https://apis.data.go.kr/B554287/provider/providerList` `pageNo, numOfRows=1000`. 전체 쪽을 차례로 받는다 (4-5) | `places` | `signguName`이 `서울특별시 중구`이고 4-5의 사업구분에 맞는 곳. `providerId`가 같으면 한 줄로 묶고 서비스 이름을 모은다 |
| `facility` 사회복지시설 | `https://apis.data.go.kr/B554287/sclWlfrFcltInfoInqirService1/getFcltListInfoInqire2` `pageNo=1, numOfRows=200, jrsdSggCd=1114000000` + 기본정보 `.../getFcltByBassInfoInqire2` 같은 인자 | `places` | `fcltKindCd`가 `01`로 시작하거나 `060101`(사회복지관)인 시설. 주소(`fcltAddr`, `fcltDtl_1Addr`)와 전화(`fcltTelNo`)는 기본정보에서 `fcltCd`가 같으면 그것으로, 없으면 **시설명이 정확히 같고 한 곳뿐일 때만** 붙인다 |
| `meal` 무료급식소 | `https://api.data.go.kr/openapi/tn_pubr_public_free_mlsv_api` `pageNo=1, numOfRows=3000, type=xml` | `places` | 주소가 `config.MEAL_ADDRESS_PREFIXES`(기본 `["서울특별시 중구"]`)로 시작하는 곳. 운영종료일자가 지난 곳은 저장하되 조회에서 뺀다 |
| `weather` 기상특보 | `https://apis.data.go.kr/1360000/WthrWrnInfoService/getPwnCd` `pageNo=1, numOfRows=50, dataType=XML, fromTmFc=오늘-6일, toTmFc=오늘(YYYYMMDD)`. `areaCode`는 `L1100400`(서울서북권. 중구가 여기에 속한다)과 `L1100000`(서울 전체), `warningType`은 `3`과 `12`. 합쳐 4번 부른다 | `weather_alerts` | 발효 중인 한파·폭염 특보 |

- **민간 자원(`resource`)은 만들지 않는다.** 12-18에 중구 자원이 아동 돌봄 1건뿐이라 제외로 정했다.
- 응답 구조: 복지서비스는 바깥 `<wantedList>`, 목록 한 줄은 `<servList>`, 상세는 `<wantedDtl>`, 성공은 `resultCode 0`, 결과 없음은 `40`이다. 나머지 API는 `<response><header><resultCode>`이며 성공은 `00`, 결과 없음은 `03 NO_DATA` 또는 `40 NO DATA FOUND`다(시설 API에서 `40`을 확인했다). **결과 없음은 오류가 아니라 빈 결과다.** 기상특보의 `03`은 "특보 없음"이다.
- 목록은 `totalCount`만큼 다 받을 때까지 쪽을 넘긴다. 받은 줄 수가 `totalCount`보다 적으면 실패로 보고 저장하지 않는다.
- 같은 이름의 태그가 여러 번 나오면 목록으로 모은다. `applmetList`, `inqplCtadrList` 같은 목록형 항목은 한 개만 와도 목록으로 둔다.

### 4-1. 상세를 받을 서비스

중앙부처 상세는 하루 100건이 한도다. 다음만 받는다.

1. `data/service-matching.json`의 `services`에 있는 ID 중 **중앙부처 목록에 있는 것**. 지금은 7개다. `WLF00002518`은 지자체 서비스이므로 지자체 상세로 받는다
2. `config.CENTRAL_PRIORITY_IDS`: `WLF00003191`, `WLF00001093`, `WLF00005442`, `WLF00000072`, `WLF00001164`, `WLF00003248`, `WLF00001177`, `WLF00001155`, `WLF00005004`, `WLF00003252`, `WLF00006237`, `WLF00006265`

둘을 합쳐 중복을 빼고, 이미 오늘 받은 상세는 다시 부르지 않는다. 지금 기준으로 목록 2번과 상세 14번, 합쳐 16번이다. 한 번 갱신에서 중앙부처 호출은 30건을 넘지 않게 한다. 상세 하나가 실패하면 그 서비스만 상세 없이 두고 계속한다. 이전에 받은 상세가 있으면 지우지 않는다.

### 4-2. 복지서비스 공통 형식

두 API의 필드 이름이 다르므로 `welfare_services.detail`(jsonb)에 아래 공통 형식으로 넣는다. 원본 응답 dict는 `detail.raw`에 그대로 둔다.

| 공통 필드 | 중앙부처 | 지자체 |
| --- | --- | --- |
| `name`, `summary` | `servNm`, `servDgst` | 같음 |
| `org` | `jurMnofNm` + 공백 + `jurOrgNm` | `bizChrDeptNm` |
| `region` | `"전국"` | `ctpvNm` + 공백 + `sggNm` |
| `life`, `themes` | `lifeArray`, `intrsThemaArray` | `lifeNmArray`, `intrsThemaNmArray` |
| `target` | `tgtrDtlCn` (상세) | `sprtTrgtCn` (상세) |
| `criteria`, `benefit` | `slctCritCn`, `alwServCn` (상세) | 같음 |
| `apply` (항상 목록) | `applmetList` → `[{name: servSeDetailNm, link: servSeDetailLink}]` | `[{name: aplyMtdCn, link: null}]`(상세), 상세가 없으면 목록의 `aplyMtdNm` |
| `contacts` | `inqplCtadrList` → `[{name: servSeDetailNm, value: servSeDetailLink}]`. 없으면 목록의 `rprsCtadr`를 `{name: "대표 문의처"}`로 | `inqplCtadrList` → `[{name: wlfareInfoReldNm, value: wlfareInfoReldCn}]` |
| `link` | `servDtlLink` | 같음 (목록에서) |
| `has_detail` | 상세를 받았으면 `true` | 같음 |

- 문장 필드는 앞뒤 빈칸만 자르고 **줄바꿈, 기호, 띄어쓰기를 바꾸지 않는다.** 요약하거나 다듬지 않는다.
- 상세를 받지 못한 서비스의 `target`, `criteria`는 `null`이다. 요약(`summary`)으로 채우지 않는다.
- `welfare_services.target` 컬럼에는 `detail.target`과 같은 값을 넣는다. 지자체는 `region_code = '11140'`, 중앙부처는 `null`이다.
- 목록형 항목이 비었으면 빈 목록 `[]`이다.

### 4-3. 장소 공통 형식

`places`에 `kind`, `name`, `address`, `lat`, `lng`, `phone`, `source_id`, `cache`, `fetched_at`을 넣는다. 시설은 `source_id`에 `srvInstId`(중구 79곳 모두에 있다. `fcltCd`는 55곳에만 있어 쓰지 않는다), 제공기관은 `providerId`, 급식소는 시설명과 주소를 합친 값의 SHA-1 앞 16자리를 쓴다.

- **다시 받아도 `places.id`가 바뀌면 안 된다.** 상담 기록(`service_links.place_id`)과 저장한 추천이 이 번호를 가리킨다. `(kind, source_id)`로 `ON CONFLICT DO UPDATE` 하고, 새 응답에서 사라진 곳은 `service_links`가 가리키지 않을 때만 지운다. 가리키고 있으면 `extra.gone = true`로 두고 조회에서 뺀다.
- 같은 시설이 두 번 등록된 경우가 있다(띄어쓰기만 다른 `정담재활주야간보호센터`). `kind_code`가 같고 빈칸을 뺀 이름이 같으면 한 곳만 넣고, `fcltCd`가 있는 쪽을 남긴다. `남산실버복지센터`는 이름이 같아도 재가시설과 요양원으로 종류가 다르므로 둘 다 둔다.
- 전화번호가 `000-0000`처럼 임시값이면 `null`로 둔다. 대표자 이름과 이메일은 저장하지 않는다.
- **좌표가 없으면 `lat`, `lng`는 `null`이다. 주소로 좌표를 어림잡거나 외부 지도 API로 바꾸지 않는다.** 시설과 제공기관은 원천에 좌표가 없다. 급식소만 `latitude`, `longitude`가 있다.
- 추천 화면이 시설 종류와 급식 시간을 보여 줘야 하므로 `places.extra`(jsonb)에 다음을 넣는다.
  - 시설: `{kind_code: fcltKindCd, kind_name: fcltKindNm}`
  - 제공기관: `{services: [{type, name}]}`
  - 급식소: `{place: 급식장소, target: 급식대상, days: 급식요일, time: 급식시간, closed: 운영 종료 여부}`
- `name`에 이런 정보를 덧붙이지 않는다.

### 4-4. 기상특보 판정

- `cancel`이 1인 기록과 `command`가 6(정정)인 기록은 먼저 뺀다. 정정은 앞선 발표의 문구를 고친 것이라 발효 여부를 바꾸지 않는다.
- 남은 기록을 같은 `areaCode`와 `warnVar`끼리 발표시각(`tmFc`) 순으로 보고, 가장 최근 기록의 `command`가 1(발표)·3(연장)·7(변경발표)이면 발효 중, 2(해제)·8(변경해제)이면 끝난 것이다. 주의보가 경보로 바뀔 때처럼 같은 시각에 7과 8이 함께 오면 7을 따른다.
- 두 구역 중 하나라도 발효 중이면 발효 중이다. 둘 다면 경보를 먼저, 같으면 `L1100400`을 쓴다. 한 종류에 한 줄만 저장한다.
- `kind`는 `warnVar` 3이면 `cold`, 12면 `heat`. `level`은 `warnStress` 0이면 `한파주의보`/`폭염주의보`, 1이면 `한파경보`/`폭염경보`.
- `weather_alerts`의 `region_code`는 `11140`으로 넣는다(서울서북권 특보를 중구에 적용한다는 뜻이며, 이 사실을 `config.py` 주석에 적는다). 특보가 실제로 있을 때의 응답은 아직 받아 보지 못했으므로, 모르는 값이 오면 특보로 넣지 않고 경고를 로그에 남긴다.
- 특보가 없으면 그 지역의 줄을 모두 지운다. 오래된 특보가 남아 점수를 올리면 안 된다.

### 4-5. 제공기관은 따로 받는다

12-17에 미리보기로 확인했더니 `serviceTypeName`을 넣어도 **전국 159,950건이 걸러지지 않고 그대로 왔다.** 1,000건씩 약 160번을 불러야 하므로 화면의 요청 하나로 처리하지 않는다.

- 명령으로 받는다: `cd server && python -m app.welfare.fetch provider`. 쪽마다 진행 상황을 한 줄로 찍고, 실패한 쪽은 한 번 더 시도한다. 끝까지 받은 뒤에만 DB에 넣는다.
- 첫 쪽은 `serviceTypeName=노인돌봄종합서비스`로 불러 본다. `totalCount`가 10,000보다 작고 줄이 모두 그 사업구분이면 걸러지는 것이므로, 아래 사업구분마다 따로 받는 쪽으로 바꾼다.
- 남길 사업구분: `노인돌봄종합서비스`, `일상돌봄서비스`, `가사간병방문지원`, `긴급돌봄지원`. `지역사회서비스투자`는 `serviceName`에 `노인`, `실버`, `어르신`, `돌봄` 중 하나가 있을 때만 남긴다.
- 중구로 거른 결과를 `data/samples/provider_junggu.json`에 저장한다(대표자 이름과 이메일은 빼고). 전국 원본은 저장하지 않는다.
- `POST /admin/cache/refresh`에 `provider`가 오면 받지 않고 `error: "use_command"`로 답한다.

## 5. 저장해 둔 응답 (`sample`)

`data/samples/`에 사람이 미리 받은 원본 응답이 있다. 실제 내용은 직접 열어 확인한다.

| 파일 | 내용 |
| --- | --- |
| `national_welfare_list_elderly.xml`, `national_welfare_list_elderly_p2.xml` | 중앙부처 목록 100건 + 30건. **중앙부처 상세는 없다** |
| `local_welfare_list_junggu.xml`, `local_welfare_detail.xml` | 중구 목록 4건, 상세 1건(`WLF00002518`) |
| `facility_list_junggu.xml` | 중구 시설 79건. 주소와 전화는 없다 |
| `free_meal_all.csv` | 전국 급식소 1,281건. 중구는 1곳이고 2024-07-26에 운영을 끝냈다 |
| `weather_warning_empty.xml` | 특보가 없을 때의 응답(`03`) |

제공기관 예시는 아직 없다. `provider_junggu.json`이 없으면 0건으로 두고 정상으로 처리한다.

- 예시의 `fetched_at`은 켠 시각이 아니라 파일을 받은 날인 `config.SAMPLE_FETCHED_AT`(`2026-12-17T00:00:00+09:00`)이다.

- `load_samples(conn)`: `cache_status`에 줄이 없는 원천만 이 파일로 채우고 `cache = 'sample'`로 둔다. 이미 받은 자료를 덮어쓰지 않는다. 주기 작업이 처음 돌 때(서버가 켜진 직후) 부른다. 시험에서는 주기 작업이 돌지 않으므로 직접 부른다.
- 파일 위치는 실행한 폴더와 상관없이 저장소 루트의 `data/samples`로 찾는다.
- `free_meal_all.csv`는 지금 CP949다. UTF-8(BOM 포함)로 먼저 읽고 실패하면 CP949로 읽는다. 한국어 열 이름(`시설명`, `소재지도로명주소`, `소재지지번주소`, `전화번호`, `급식장소`, `급식대상`, `급식시간`, `급식요일`, `운영종료일자`, `위도`, `경도`)을 API 필드 이름으로 바꿔 같은 코드로 처리한다.
- `data/public-samples.json`은 화면의 예시 데이터다. 같은 원본에서 만든 것이므로 서버에서는 읽지 않는다.
- API로 받은 응답은 `data/samples/live/<원천>-<YYYYMMDD>.xml`로 저장할 수 있게 하되, **기본은 끈다**(`config.SAVE_LIVE = False`). 저장할 때 요청 주소를 파일에 쓰지 않는다.

## 6. 갱신

### 6-1. `POST /admin/cache/refresh` (`admin`)

`{source}`. `source`는 4장의 원천 이름 중 하나. 없으면 400.

- 그 원천만 다시 받는다. **모두 받은 다음** 한 트랜잭션에서 기존 줄을 바꾸고 `cache_status`(`source`, `cache`, `count`, `fetched_at`, `error`)를 갱신한다. 중간에 실패하면 이미 저장한 자료를 지우지 않고 그대로 둔다.
- 응답: `{source, cache: "live" | "sample", count, fetched_at, error}`. 실패하면 `cache`는 지금 DB에 남은 값, `error`는 `"auth" | "timeout" | "limit" | "upstream"` 중 하나. 실패하면 `cache_status.error`만 바꾸고 `cache`, `count`, `fetched_at`은 마지막으로 성공한 값을 둔다. HTTP는 200이다.
- 인증키가 없으면 부르지 않고 `error: "no_key"`.
- 요청 시간 제한 10초, 실패 시 재시도 1번.

### 6-2. 주기 작업 (`jobs.py`)

- `JOBS = [(600, run)]` 하나다. `run()`은 `load_samples()`를 부른 뒤 기상특보만 다시 받는다. 인증키가 없으면 부르지 않는다. 실패하면 마지막 저장값을 둔다.
- 복지서비스와 장소는 자동으로 다시 받지 않는다. 하루 한도 때문이다.

### 6-3. 인증키 보호

- 로그와 예외 메시지에 요청 URL을 쓰지 않는다. `httpx` 예외는 종류만 남긴다.
- 응답 본문에서 `SERVICE_KEY_IS_NOT_REGISTERED`, `LIMITED_NUMBER_OF_SERVICE_REQUESTS_EXCEEDS` 같은 문구를 보고 `auth`, `limit`으로 바꾼다.
- `httpx` 기본 로거가 URL을 찍지 않게 `httpx` 로거 수준을 `WARNING`으로 올린다.

## 7. 조회 함수와 경로

에이전트(P13)는 아래 함수를 **직접 부른다.** 이름과 인자를 그대로 만든다.

```python
search_services(conn, region_code=None, target=None, keywords=None, limit=10) -> list[dict]
get_service(conn, service_id) -> dict | None
search_places(conn, lat=None, lng=None, radius_m=1500, types=None) -> list[dict]
active_alerts(conn, region_code) -> list[dict]
```

- `search_services`: `region_code`가 있으면 `local` 중 그 지역과 `central` 전체. `target`은 `life`나 이름·요약에 들어 있는지로 본다. 공공데이터의 생애주기 이름은 `노년`이라 `노인`만 찾으면 134건 중 20건만 나온다. **`노인`과 `어르신`이 오면 `노년`도 함께 찾는다.** `keywords`는 이름·요약·관심주제 중 하나라도 들어 있으면 맞다. 결과는 `[{source, service_id, name, summary, has_detail, cache, fetched_at}]`, 상세가 있는 것을 먼저, 그다음 이름순. 상한은 `limit`이며 200까지 받는다.
- `get_service`: `{source, service_id, name, summary, org, region, target, criteria, benefit, apply, contacts, link, has_detail, cache, fetched_at}`. 없으면 `None`.
- `search_places`: `types`의 기본은 `["provider", "facility", "meal"]`. 좌표가 있는 장소는 하버사인 거리로 `radius_m` 안만 남기고, **좌표가 없는 장소는 빼지 않고 `distance_m: null`로 둔다.** 기준 좌표(`lat`, `lng`)가 `null`이면 모든 장소의 `distance_m`이 `null`이다. 먼저 위경도 범위로 SQL에서 거른 뒤 거리를 계산한다. 순위를 매기지 않는다. 정렬은 종류, 이름순이다. 결과는 `[{place_id, kind, name, address, phone, lat, lng, distance_m, extra, cache, fetched_at}]`. 운영 종료한 급식소는 넣지 않는다.
- `active_alerts`: `[{kind, level, starts_at, ends_at}]`.

| 메서드 | 경로 | 역할 | 응답 |
| --- | --- | --- | --- |
| GET | `/welfare/services` | `worker`, `admin` | `{items, next_cursor: null, cache, fetched_at}`. 쿼리 `region`, `target`, `keyword` |
| GET | `/welfare/services/{service_id}` | `worker`, `admin` | `get_service()` 결과. 없으면 404 |
| GET | `/places/nearby` | `worker`, `admin` | `{items, next_cursor: null, cache, fetched_at}`. 쿼리 `lat`, `lng`, `radius_m`(100~10000), `types`(쉼표 구분). `resource`가 오면 400 |
| GET | `/weather/alerts` | `worker`, `admin` | `{items, cache, fetched_at}`. 쿼리 `region` |

- 목록 응답의 `cache`는 **조회한 원천**(`cache_status`) 중 하나라도 `sample`이면 `sample`이고, `fetched_at`은 그중 가장 오래된 값이다. 결과가 0건이어도 값이 있어야 한다. 특히 특보는 '없음'이 정상이므로 언제 확인했는지가 중요하다.
- `GET /welfare/services`는 `limit` 쿼리를 받지 않고 50개까지 준다.
- 시각은 `core.time.iso()`로 KST를 쓴다.

## 8. 시험 (`tests/test_welfare.py`)

**시험에서 실제 공공 API를 부르지 않는다.** `httpx` 호출은 가짜로 바꾼다.

1. 인증키 없이 `load_samples()`를 부르면 네 경로가 모두 `cache: "sample"`로 답한다. 특보는 `items: []`이면서 `fetched_at`이 있다. 두 번 불러도 줄 수가 같다.
2. `data/samples/local_welfare_detail.xml`의 `sprtTrgtCn` 원문과 `GET /welfare/services/{id}`의 `target`이 글자까지 같다.
3. 상세를 받지 못한 중앙부처 서비스의 `target`은 `null`이다.
4. 가짜 응답에서 `applmetList`가 한 개만 와도 `apply`는 목록이다.
5. 빈 값 요청변수가 요청에 들어가지 않는다(가짜 클라이언트가 받은 `params` 확인).
6. 갱신 도중 예외가 나면 기존 줄 수와 `fetched_at`이 그대로다. 성공하면 같은 시설의 `places.id`가 갱신 전과 같다.
7. 인증키를 `TESTKEY123`으로 두고 실패시킨 뒤 로그, 응답 본문, `data/samples/` 어디에도 `TESTKEY123`이 없다.
8. 좌표가 없는 시설은 `distance_m: null`이고 결과에서 빠지지 않는다. 좌표가 있는 급식소는 반경 밖이면 빠진다(예시에는 중구 급식소가 없으므로 시험 안에서 급식소 두 곳을 넣는다).
9. 운영종료일자가 지난 급식소는 `/places/nearby`에 나오지 않는다.
10. 특보: 발표 → 해제 순서면 발효 중이 아니다. 발표 → 정정이면 발효 중이다. `cancel=1`이면 아니다. 서북권만 발효 중이어도 발효 중이다. `NO_DATA`면 `items: []`이고 기존 줄이 지워진다.
11. `types=resource`는 400이다.
12. 시설 목록 중 아동·장애인 시설(`fcltKindCd`가 `02`, `03`으로 시작)은 저장되지 않는다.

13. `search_services(conn, "11140", target="노인", limit=200)`의 결과에 `data/service-matching.json`의 서비스 8개가 모두 있다.
14. 예시 시설 중 `kind_code`가 `010401`인 곳은 23곳이다(24건 중 중복 1건).
15. 제공기관: 여러 사업구분과 다른 지역이 섞인 가짜 응답에서 중구의 남길 사업구분만 저장된다. 경로로 부르면 `use_command`다.

실행: `cd server && python -m pytest -q`

## 9. 하지 말 것

- 추천 규칙, LLM 호출, 화면, 민간 자원을 만들지 않는다.
- 좌표를 지어내거나 외부 지도·지오코딩 API를 부르지 않는다.
- 새 패키지를 넣지 않는다. XML은 표준 라이브러리 `xml.etree.ElementTree`로 읽는다.
- 커밋하지 않는다. 하위 에이전트를 띄우지 않는다. 같은 오류를 두 번 고쳐도 안 되면 멈추고 알린다.
- 시험이 실패하면 기대값이 아니라 구현을 고친다.

## 10. 끝나면 보고할 것

- 시험의 실제 출력
- 바꾼 파일, 원천별로 `sample`로 들어간 건수
- 명세에서 애매해서 직접 정한 것과 이유, 확인하지 못한 것(실제 API 응답 모양을 확인하지 못한 원천은 그렇게 적는다)
- 사람이 현장에서 할 일: 키를 넣고 `POST /admin/cache/refresh`를 원천별로 한 번씩 부르는 순서, 중앙부처 호출 건수, 제공기관 명령을 돌리는 방법과 걸리는 시간
