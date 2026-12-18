"""공공데이터 API → data/cache/*.json (공통 형식).

현장 시작 직후 1회 실행하고 결과를 커밋한다. 서버와 에이전트는 data/cache 만 읽는다.
API 호출이 실패하면 data/samples 의 저장본(xml/csv)으로 대신 만든다.

  python scripts/build_cache.py            # API 호출 (실패 시 샘플)
  python scripts/build_cache.py --offline  # API 없이 샘플로만
"""
import csv
import json
import sys
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SAMPLES = ROOT / "data" / "samples"
CACHE = ROOT / "data" / "cache"
TODAY = date.today().isoformat()
OFFLINE = "--offline" in sys.argv

B = "https://apis.data.go.kr/B554287"
NATIONAL = f"{B}/NationalWelfareInformationsV001"
LOCAL = f"{B}/LocalGovernmentWelfareInformations"
JUNGGU_LAW_CD = "1114000000"  # 법정동코드 (시설·민간자원)

# 에이전트_설계.md 6장 시연 우선 서비스 (중앙부처 상세는 하루 100건 제한이라 이것만)
PRIORITY_IDS = [
    "WLF00003191", "WLF00001093", "WLF00005442", "WLF00000072",
    "WLF00001164", "WLF00003248", "WLF00001177", "WLF00001155",
    "WLF00005004", "WLF00003252", "WLF00006237", "WLF00006265",
]
LOCAL_DETAIL_MAX = 30
PROVIDER_TYPES = ["노인돌봄종합서비스", "가사간병방문지원", "지역사회서비스투자"]

stats = {}


# ---------- 공통 ----------
def load_key():
    env = ROOT / ".env"
    if env.exists():
        for line in env.read_text(encoding="utf-8").splitlines():
            if line.startswith("DATA_GO_KR_KEY_DECODING="):
                return line.split("=", 1)[1].strip()
    return ""


KEY = "" if OFFLINE else load_key()


def to_obj(el):
    """XML 요소 → dict/str. 같은 태그가 반복되면 list."""
    kids = list(el)
    if not kids:
        t = (el.text or "").strip()
        return t or None
    out = {}
    for k in kids:
        v = to_obj(k)
        if k.tag in out:
            if not isinstance(out[k.tag], list):
                out[k.tag] = [out[k.tag]]
            out[k.tag].append(v)
        else:
            out[k.tag] = v
    return out


def records(root, tag):
    return [to_obj(e) for e in root.iter(tag)]


def fetch_xml(url, params):
    """API 호출 → XML root. 실패(키 없음·오류 코드·네트워크)면 None."""
    if not KEY:
        return None
    q = {"serviceKey": KEY, **{k: v for k, v in params.items() if v not in (None, "")}}
    try:
        with urllib.request.urlopen(f"{url}?{urllib.parse.urlencode(q)}", timeout=20) as r:
            root = ET.fromstring(r.read())
    except Exception as e:  # noqa: BLE001
        print(f"  ! {url.rsplit('/', 1)[-1]} 실패: {e}")
        return None
    code = root.findtext(".//resultCode")
    if code not in (None, "0", "00", "03"):
        print(f"  ! {url.rsplit('/', 1)[-1]} 오류 {code}: {root.findtext('.//resultMsg') or root.findtext('.//resultMessage')}")
        return None
    return root


def sample_xml(name):
    p = SAMPLES / name
    return ET.parse(p).getroot() if p.exists() else None


def get(url, params, sample, name):
    root = fetch_xml(url, params)
    if root is not None:
        stats.setdefault(name, set()).add("API")
        return root
    if sample:
        stats.setdefault(name, set()).add(f"샘플({sample})")
    return sample_xml(sample) if sample else None


def as_list(v):
    if v is None:
        return []
    return v if isinstance(v, list) else [v]


def stamp(items, source):
    for it in items:
        it["source"] = source
        it["collected_at"] = TODAY
    return items


def save(name, items, source):
    CACHE.mkdir(parents=True, exist_ok=True)
    data = {"source": source, "collected_at": TODAY, "count": len(items), "items": items}
    (CACHE / name).write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"  → {name}: {len(items)}건 [{', '.join(sorted(stats.get(name, ['API 0건'])))}]")


# ---------- 1·2. 복지서비스 (공통 형식) ----------
def welfare_common(lst, det, level):
    nat = level == "중앙"
    d = det or {}
    if nat:
        org = " ".join(x for x in (lst.get("jurMnofNm"), lst.get("jurOrgNm")) if x)
        region = "전국"
        apply_ = [{"name": a.get("servSeDetailNm"), "link": a.get("servSeDetailLink")}
                  for a in as_list(d.get("applmetList")) if isinstance(a, dict)]
        contacts = [{"name": c.get("servSeDetailNm"), "value": c.get("servSeDetailLink")}
                    for c in as_list(d.get("inqplCtadrList")) if isinstance(c, dict)]
    else:
        org = lst.get("bizChrDeptNm") or d.get("bizChrDeptNm")
        region = " ".join(x for x in (lst.get("ctpvNm"), lst.get("sggNm")) if x) or None
        apply_ = d.get("aplyMtdCn") or lst.get("aplyMtdNm")
        contacts = [{"name": c.get("wlfareInfoReldNm"), "value": c.get("wlfareInfoReldCn")}
                    for c in as_list(d.get("inqplCtadrList")) if isinstance(c, dict)]
    if not contacts and lst.get("rprsCtadr"):
        contacts = [{"name": "대표 문의처", "value": lst["rprsCtadr"]}]
    return {
        "id": lst.get("servId"),
        "name": lst.get("servNm"),
        "summary": lst.get("servDgst"),
        "level": level,
        "org": org or None,
        "region": region,
        "life": lst.get("lifeArray") if nat else lst.get("lifeNmArray"),
        "themes": lst.get("intrsThemaArray") if nat else lst.get("intrsThemaNmArray"),
        "target": d.get("tgtrDtlCn") if nat else d.get("sprtTrgtCn"),
        "criteria": d.get("slctCritCn"),
        "benefit": d.get("alwServCn"),
        "apply": apply_ or None,
        "contacts": contacts,
        "link": lst.get("servDtlLink"),
        "has_detail": bool(det),
    }


def build_national():
    name, src = "national_welfare.json", "중앙부처복지서비스(15090532)"
    items, seen = [], set()
    for page, sample in ((1, "national_welfare_list_elderly.xml"), (2, "national_welfare_list_elderly_p2.xml")):
        root = get(f"{NATIONAL}/NationalWelfarelistV001",
                   {"callTp": "L", "pageNo": page, "numOfRows": 100, "lifeArray": "006", "orderBy": "popular"},
                   sample, name)
        for r in records(root, "servList") if root is not None else []:
            if r.get("servId") not in seen:
                seen.add(r.get("servId"))
                items.append(r)
    details = {}
    for sid in PRIORITY_IDS:
        if sid in seen:
            root = fetch_xml(f"{NATIONAL}/NationalWelfaredetailedV001", {"callTp": "D", "servId": sid})
            if root is not None:
                details[sid] = to_obj(root)
    print(f"  중앙부처 상세 {len(details)}/{len(PRIORITY_IDS)}건")
    save(name, stamp([welfare_common(r, details.get(r.get("servId")), "중앙") for r in items], src), src)


def build_local():
    name, src = "local_welfare_junggu.json", "지자체복지서비스(15108347)"
    items, seen = [], set()
    for sgg, sample in (("중구", "local_welfare_list_junggu.xml"), ("", None)):
        root = get(f"{LOCAL}/LcgvWelfarelist",
                   {"pageNo": 1, "numOfRows": 100, "lifeArray": "006", "ctpvNm": "서울특별시",
                    "sggNm": sgg, "arrgOrd": "001"}, sample, name)
        for r in records(root, "servList") if root is not None else []:
            if r.get("servId") not in seen:
                seen.add(r.get("servId"))
                items.append(r)
    details = {}
    for r in items[:LOCAL_DETAIL_MAX]:
        root = fetch_xml(f"{LOCAL}/LcgvWelfaredetailed", {"servId": r["servId"]})
        if root is not None:
            details[r["servId"]] = to_obj(root)
    sample_det = sample_xml("local_welfare_detail.xml")
    if sample_det is not None:  # 샘플 상세는 API로 못 받았을 때만 채운다
        d = to_obj(sample_det)
        details.setdefault(d.get("servId"), d)
    print(f"  지자체 상세 {len(details)}건")
    save(name, stamp([welfare_common(r, details.get(r.get("servId")), "지자체") for r in items], src), src)


# ---------- 3. 제공기관 (중구, providerId로 묶음) ----------
def build_providers():
    name, src = "providers_junggu.json", "사회서비스 제공기관 정보 검색_GW"
    rows = []
    for t in PROVIDER_TYPES:
        root = fetch_xml(f"{B}/provider/providerList", {"pageNo": 1, "numOfRows": 1000, "serviceTypeName": t})
        if root is not None:
            stats[name] = {"API"}
            rows += records(root, "item")
    if not rows:
        stats[name] = {"샘플(provider_list_all.xml)"}
        root = sample_xml("provider_list_all.xml")
        rows = records(root, "item") if root is not None else []
    by_id = {}
    for r in rows:
        addr = r.get("loadAddress") or r.get("address") or ""
        if not addr.startswith("서울특별시 중구"):
            continue
        p = by_id.setdefault(r.get("providerId"), {
            "id": r.get("providerId"), "name": r.get("providerName"),
            "address": " ".join(x for x in (addr.strip(), r.get("loadAddressDetail")) if x),
            "tel": r.get("telNumber"), "services": []})
        svc = {"type": r.get("serviceTypeName"), "name": r.get("serviceName")}
        if svc not in p["services"]:
            p["services"].append(svc)
    save(name, stamp(list(by_id.values()), src), src)


# ---------- 4. 공통코드 ----------
def build_codes():
    name, src = "common_codes.json", "사회서비스 공통코드 조회_GW"
    out = []
    for kind, path, params, sample in (
        ("signgu_seoul", "signgu", {"sido": "008"}, "code_signgu_seoul.xml"),
        ("service_type", "serviceType", {}, "code_servicetype.xml"),
    ):
        root = get(f"{B}/common/{path}", {"pageNo": 1, "numOfRows": 100, **params}, sample, name)
        for r in records(root, "item") if root is not None else []:
            r["kind"] = kind
            out.append(r)
    save(name, stamp(out, src), src)


# ---------- 5. 사회복지시설 (중구) ----------
def build_facilities():
    name, src = "facilities_junggu.json", "사회복지시설정보서비스 현황"
    base = f"{B}/sclWlfrFcltInfoInqirService1"
    root = get(f"{base}/getFcltListInfoInqire2", {"pageNo": 1, "numOfRows": 200, "jrsdSggCd": JUNGGU_LAW_CD},
               "facility_list_junggu.xml", name)
    items = records(root, "item") if root is not None else []
    info = fetch_xml(f"{base}/getFcltByBassInfoInqire2", {"pageNo": 1, "numOfRows": 200, "jrsdSggCd": JUNGGU_LAW_CD})
    if info is not None:  # 주소·전화 병합 (시설명 기준)
        extra = {r.get("fcltNm"): r for r in records(info, "item")}
        for it in items:
            for k, v in extra.get(it.get("fcltNm"), {}).items():
                it.setdefault(k, v)
    save(name, stamp(items, src), src)


# ---------- 6. 무료급식소 (서울 전체: 중구는 운영 중인 곳이 없음) ----------
CSV_MAP = {"시설명": "fcltyNm", "소재지도로명주소": "rdnmadr", "소재지지번주소": "lnmadr",
           "운영기관명": "operInstitutionNm", "전화번호": "phoneNumber", "급식장소": "mlsvPlace",
           "급식대상": "mlsvTrget", "급식시간": "mlsvTime", "급식요일": "mlsvDate",
           "운영시작일자": "operOpenDate", "운영종료일자": "operCloseDate", "위도": "latitude",
           "경도": "longitude", "데이터기준일자": "referenceDate", "제공기관코드": "insttCode",
           "제공기관명": "insttNm"}


def build_free_meal():
    name, src = "free_meal_seoul.json", "전국무료급식소 표준데이터"
    root = fetch_xml("https://api.data.go.kr/openapi/tn_pubr_public_free_mlsv_api",
                     {"pageNo": 1, "numOfRows": 3000, "type": "xml"})
    items = [r for r in records(root, "item")
             if (r.get("rdnmadr") or r.get("lnmadr") or "").startswith("서울")] if root is not None else []
    stats[name] = {"API"}
    if not items:
        stats[name] = {"샘플(free_meal_all.csv)"}
        raw = (SAMPLES / "free_meal_all.csv").read_bytes()
        try:
            text = raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = raw.decode("cp949")
        items = [{CSV_MAP.get(k, k): (v.strip() or None) for k, v in row.items()}
                 for row in csv.DictReader(text.splitlines()) if (row.get("소재지도로명주소") or row.get("소재지지번주소") or "").startswith("서울")]
    for it in items:
        end = it.get("operCloseDate")
        it["closed"] = bool(end) and end < TODAY
        for k in ("latitude", "longitude"):
            try:
                it[k] = float(it[k]) if it.get(k) else None
            except ValueError:
                it[k] = None
    save(name, stamp(items, src), src)


# ---------- 8. 민간 자원 (중구) ----------
def build_resources():
    name, src = "resources_junggu.json", "자원정보서비스 현황(15001839)"
    root = get(f"{B}/resrceInfoInqireService2/getPrvateResrcInfoInqire2",
               {"pageNo": 1, "numOfRows": 100, "jrsdSggCd": JUNGGU_LAW_CD}, "resource_list_junggu.xml", name)
    save(name, stamp(records(root, "item") if root is not None else [], src), src)


if __name__ == "__main__":
    print(f"모드: {'오프라인(샘플만)' if not KEY else 'API'} · 수집일 {TODAY}")
    for fn in (build_national, build_local, build_providers, build_codes,
               build_facilities, build_free_meal, build_resources):
        print(fn.__name__)
        try:
            fn()
        except Exception as e:  # noqa: BLE001 — 하나가 실패해도 나머지는 만든다
            print(f"  ! {fn.__name__} 실패: {e}")
