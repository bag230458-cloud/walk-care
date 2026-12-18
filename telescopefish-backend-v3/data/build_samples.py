"""공공데이터 응답 예시(XML)에서 매칭 규칙에 쓰는 서비스와 시설만 뽑아 public-samples.json을 만든다.

사용법: python3 data/build_samples.py <walk-care 저장소>/data/samples
"""
import json
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

here = Path(__file__).parent
src = Path(sys.argv[1])
rules = json.loads((here / "service-matching.json").read_text(encoding="utf-8"))
FETCHED_AT = "2026-12-17T00:00:00+09:00"  # 응답 예시를 받은 날. 시각은 기록돼 있지 않다.


def records(name, tag):
    for el in ET.parse(src / name).getroot().iter(tag):
        yield {c.tag: (c.text or "").strip() for c in el}


services = {}
for name, source in [("national_welfare_list_elderly.xml", "central"), ("national_welfare_list_elderly_p2.xml", "central"), ("local_welfare_list_junggu.xml", "local")]:
    for r in records(name, "servList"):
        if r["servId"] in rules["services"]:
            services[r["servId"]] = {
                "name": r["servNm"], "source": source, "summary": r["servDgst"], "link": r["servDtlLink"],
                "org": r.get("jurMnofNm") or r.get("bizChrDeptNm"), "contact": r.get("rprsCtadr") or None,
                "target": None, "apply": r.get("aplyMtdNm") or None,
            }
detail = ET.parse(src / "local_welfare_detail.xml").getroot()
services[detail.findtext("servId")].update(
    target=detail.findtext("sprtTrgtCn"), contact=next(i.findtext("wlfareInfoReldCn") for i in detail.iter("inqplCtadrList") if i.findtext("wlfareInfoReldCn")))
missing = set(rules["services"]) - set(services)
assert not missing, f"응답 예시에 없는 서비스: {missing}"


def subtype(name):
    """이름에 적힌 것만 쓴다. 이름으로 알 수 없으면 None."""
    if re.search(r"데이케어|주야간", name):
        return "주야간보호"
    if re.search(r"방문|비지팅", name):
        return "방문요양"
    return None


seen, facilities = set(), []
for r in records("facility_list_junggu.xml", "item"):
    group = rules["facility_groups"].get(r["fcltKindCd"])
    key = re.sub(r"\s", "", r["fcltNm"])
    if not group or key in seen:
        continue
    seen.add(key)
    facilities.append({"name": r["fcltNm"], "group": group, "subtype": subtype(r["fcltNm"]) if group == "재가노인복지시설" else None, "source_id": r["srvInstId"]})
facilities.sort(key=lambda f: (f["group"], f["subtype"] is None, f["name"]))
for i, f in enumerate(facilities):
    f["id"] = 301 + i

out = {"fetched_at": FETCHED_AT, "services": services, "facilities": facilities}
(here / "public-samples.json").write_text(json.dumps(out, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
print(f"서비스 {len(services)}개, 시설 {len(facilities)}곳")
