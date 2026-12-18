from __future__ import annotations

import os
from pathlib import Path

PACKAGE_ROOT = Path(__file__).resolve().parents[3]
DATA_DIR = PACKAGE_ROOT / "data"
SAMPLES_DIR = DATA_DIR / "samples"

SOURCE_FETCHED_AT = "2026-12-17T00:00:00+09:00"
PLACE_SAMPLES_FETCHED_AT = "2026-12-18T21:00:00+09:00"
REGION_CODE = "11140"

CENTRAL_LIST_URL = "https://apis.data.go.kr/B554287/NationalWelfareInformationsV001/NationalWelfarelistV001"
CENTRAL_DETAIL_URL = "https://apis.data.go.kr/B554287/NationalWelfareInformationsV001/NationalWelfaredetailedV001"
LOCAL_LIST_URL = "https://apis.data.go.kr/B554287/LocalGovernmentWelfareInformations/LcgvWelfarelist"
LOCAL_DETAIL_URL = "https://apis.data.go.kr/B554287/LocalGovernmentWelfareInformations/LcgvWelfaredetailed"
PROVIDER_URL = "https://apis.data.go.kr/B554287/provider/providerList"
FACILITY_LIST_URL = "https://apis.data.go.kr/B554287/sclWlfrFcltInfoInqirService1/getFcltListInfoInqire2"
FACILITY_BASIC_URL = "https://apis.data.go.kr/B554287/sclWlfrFcltInfoInqirService1/getFcltByBassInfoInqire2"
MEAL_URL = "https://api.data.go.kr/openapi/tn_pubr_public_free_mlsv_api"
WEATHER_URL = "https://apis.data.go.kr/1360000/WthrWrnInfoService/getPwnCd"

CENTRAL_PRIORITY_IDS = [
    "WLF00003191", "WLF00001093", "WLF00005442", "WLF00000072",
    "WLF00001164", "WLF00003248", "WLF00001177", "WLF00001155",
    "WLF00005004", "WLF00003252", "WLF00006237", "WLF00006265",
]
MEAL_ADDRESS_PREFIXES = ["서울특별시 중구"]
SAVE_LIVE = False
REQUEST_TIMEOUT_S = 10.0


def get_api_key() -> str:
    return os.environ.get("DATA_GO_KR_KEY", "").strip()
