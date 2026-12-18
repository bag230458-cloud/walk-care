"""4C: 확인된 복지정보만 표시하는 로컬 가상(DEMO-) 조회.

승인된 실제 공공데이터 자료·키가 주입되지 않은 상태에서는 실서비스 API를 호출하지 않는다.
가상 자료는 반드시 DEMO- ID와 '가상 · 저장 응답(실시간 아님)' 출처로 표시하며,
없는 원문 링크·문의처·지원 자격·배달 가능 여부를 만들지 않는다.
"""
from __future__ import annotations

import copy
import hashlib
import json
from datetime import datetime, timezone
from typing import Any

from .database import connect, now_iso

VIRTUAL_SOURCE_TYPE = "virtual"
VIRTUAL_SOURCE_LABEL = "가상 · 저장 응답 (실시간 아님)"
REAL_SOURCE_LABEL = "확인 필요"
DEMO_COLLECTED_AT = "2026-12-18"
APP_LLM_SUMMARY = {
    "enabled": False,
    "used": False,
    "calls": 0,
    "status": "off",
    "text": None,
    "reason": "앱 LLM 기본 꺼짐 — 팀의 키·잔액·전송 범위 확인 전에는 호출하지 않음(0회). 상담 원문·식별자·센서 기록은 전송하지 않음",
}
QUESTION_BANK = [
    "실제 중구 식사 지원 대상에 해당하는지 확인 필요",
    "가정 식사 지원 신청 방법과 담당 창구 확인 필요",
    "기존에 이용 중인 서비스인지, 이용 여부가 아직 확인되지 않았는지 확인 필요",
]


def _service_card() -> dict[str, Any]:
    return {
        "card_key": "DEMO-SVC-001",
        "kind": "service",
        "service_id": "DEMO-SVC-001",
        "org_id": None,
        "title": "가상 중구 식사 지원 서비스 (DEMO-SVC-001)",
        "summary": "가상 시험용 식사 지원 서비스입니다. 실제 제도·사업이 아닙니다.",
        "support_basis": "가상 시험 자료의 설명 근거 — 식사 지원이 필요한 분의 가정 식사·급식 이용을 돕는 상황을 시험하기 위한 DEMO 항목",
        "source_type": VIRTUAL_SOURCE_TYPE,
        "source_label": VIRTUAL_SOURCE_LABEL,
        "original_link": None,
        "original_link_label": "원문 링크 없음 (가상 자료 — 실제 링크를 만들지 않음)",
        "collected_at": DEMO_COLLECTED_AT,
        "eligibility": None,
        "eligibility_label": "지원 자격: 확인 필요 (가상 자료에 자격 없음)",
        "application": None,
        "application_label": "신청 방법: 확인 필요 (가상 자료에 신청 방법 없음)",
        "contact": None,
        "contact_label": "문의처: 확인 필요 (가상 자료에 문의처 없음)",
        "days": None,
        "delivery_available": None,
        "delivery_label": "배달 가능 여부: 확인 필요",
        "questions": list(QUESTION_BANK),
        "is_virtual": True,
        "source_note": "승인된 실제 공공데이터 자료가 없어 로컬 DEMO- 가상 자료로만 시험합니다.",
    }


def _institution_card() -> dict[str, Any]:
    return {
        "card_key": "DEMO-ORG-001",
        "kind": "institution",
        "service_id": None,
        "org_id": "DEMO-ORG-001",
        "title": "가상 중구 급식소 (DEMO-ORG-001)",
        "summary": "가상 시험용 제공기관입니다. 실제 기관·시설이 아닙니다.",
        "support_basis": "가상 시험 자료의 제공기관 설명 — 실제 기관명·주소·연락처가 아닙니다.",
        "source_type": VIRTUAL_SOURCE_TYPE,
        "source_label": VIRTUAL_SOURCE_LABEL,
        "original_link": None,
        "original_link_label": "원문 링크 없음 (가상 자료 — 실제 링크를 만들지 않음)",
        "collected_at": DEMO_COLLECTED_AT,
        "eligibility": None,
        "eligibility_label": "이용 대상: 확인 필요 (가상 자료에 대상 없음)",
        "application": None,
        "application_label": "신청 방법: 확인 필요 (가상 자료에 신청 방법 없음)",
        "contact": None,
        "contact_label": "문의처: 확인 필요 (가상 자료에 문의처 없음)",
        "address": None,
        "address_label": "주소: 확인 필요 (가상 자료에 주소 없음)",
        "days": "월·수·금 (가상 운영 요일 예시)",
        "delivery_available": None,
        "delivery_label": "배달 가능 여부: 확인 필요 — 운영 요일만으로 배달 가능하다고 판단하지 않음",
        "questions": [
            "운영 요일은 가상 예시이며 실제 운영 여부는 확인 필요",
            "급식소 운영 요일만으로 가정 배달 가능 여부를 판단할 수 없음 — 별도 확인 필요",
            "이용 대상·신청 방법·문의처는 실제 자료에서 확인 필요",
        ],
        "is_virtual": True,
        "source_note": "승인된 실제 제공기관·시설·급식소 자료가 없어 로컬 DEMO- 가상 자료로만 시험합니다.",
    }


def _not_called_step(step: int, key: str, label: str, message: str) -> dict[str, Any]:
    return {
        "step": step,
        "key": key,
        "label": label,
        "status": "not_called",
        "source_type": "none",
        "source_label": REAL_SOURCE_LABEL,
        "message": message,
        "items": [],
        "checked_at": None,
    }


def _public_result(result: dict[str, Any]) -> dict[str, Any]:
    """LLM에 넘길 수 있는 공개 결과만 추리는 함수(현재 LLM 호출은 꺼져 있음).

    상담 원문·계정 ID·케이스 ID·센서 기록·개인 식별자는 포함하지 않는다.
    """
    return {
        "dataset": result.get("dataset"),
        "query": {"region": result["query"]["region"], "keyword": result["query"]["keyword"]},
        "steps": [
            {
                "step": s["step"],
                "key": s["key"],
                "status": s["status"],
                "source_type": s["source_type"],
                "items": [
                    {
                        "card_key": c.get("card_key"),
                        "title": c.get("title"),
                        "summary": c.get("summary"),
                        "support_basis": c.get("support_basis"),
                        "original_link": c.get("original_link"),
                        "collected_at": c.get("collected_at"),
                        "eligibility_label": c.get("eligibility_label"),
                        "application_label": c.get("application_label"),
                        "contact_label": c.get("contact_label"),
                        "delivery_label": c.get("delivery_label"),
                        "questions": c.get("questions", []),
                    }
                    for c in s.get("items", [])
                ],
            }
            for s in result.get("steps", [])
        ],
    }


class WelfareLookup:
    def __init__(self, db_path: str, memory_cache: dict[str, dict[str, Any]]):
        self.db_path = db_path
        self.cache = memory_cache

    @staticmethod
    def _lookup_id(cache_key: str) -> str:
        return "wl-" + hashlib.sha256(cache_key.encode("utf-8")).hexdigest()[:16]

    def lookup(
        self,
        *,
        region: str = "서울 중구",
        keyword: str = "식사 지원",
        scenario: str = "normal",
        dataset: str = "auto",
    ) -> dict[str, Any]:
        valid_scenarios = ("normal", "empty", "missing_detail", "auth_fail", "partial")
        if scenario not in valid_scenarios:
            scenario = "normal"
        if dataset not in ("auto", "real", "demo"):
            dataset = "auto"
        region = (region or "서울 중구").strip()
        keyword = (keyword or "식사 지원").strip()
        cache_key = f"{dataset}|{region}|{keyword}|{scenario}"
        lookup_id = self._lookup_id(cache_key)
        now = now_iso()

        cached = self.cache.get(lookup_id)
        if cached is not None:
            response = copy.deepcopy(cached)
            response["cached"] = True
            response["upstream_calls"] = 0
            response["served_at"] = now
            self._log(lookup_id, scenario, f"{region}|{keyword}", 0, True, response, now)
            return response

        result = self._run_lookup(lookup_id, region, keyword, scenario, dataset, now)
        self.cache[lookup_id] = copy.deepcopy(result)
        self._log(lookup_id, scenario, f"{region}|{keyword}", result["upstream_calls"], False, result, now)
        return result

    def _log(self, lookup_id: str, scenario: str, query: str, upstream_calls: int, cache_hit: bool, result: dict[str, Any], now: str) -> None:
        conn = connect(self.db_path)
        try:
            conn.execute(
                """INSERT INTO welfare_lookup_log(cache_key, scenario, query, upstream_calls, cache_hit, result_json, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (lookup_id, scenario, query, upstream_calls, 1 if cache_hit else 0, json.dumps(result, ensure_ascii=False), now),
            )
        finally:
            conn.close()

    def get_logged_result(self, lookup_id: str) -> dict[str, Any] | None:
        if not isinstance(lookup_id, str) or not lookup_id:
            return None
        conn = connect(self.db_path)
        try:
            row = conn.execute(
                "SELECT result_json FROM welfare_lookup_log WHERE cache_key=? ORDER BY id DESC LIMIT 1",
                (lookup_id,),
            ).fetchone()
            if row is None:
                return None
            return json.loads(row["result_json"])
        finally:
            conn.close()

    def _run_lookup(self, lookup_id: str, region: str, keyword: str, scenario: str, dataset: str, now: str) -> dict[str, Any]:
        base = {
            "lookup_id": lookup_id,
            "query": {"region": region, "keyword": keyword, "scenario": scenario, "dataset": dataset},
            "dataset": "virtual_demo",
            "dataset_label": "가상 (DEMO- 로컬 시험 자료)",
            "approved_real_data": False,
            "real_data_note": "승인된 실제 자료·키가 주입되지 않아 실서비스 호출은 0회입니다. DEMO- 가상 자료만 사용합니다.",
            "cached": False,
            "upstream_calls": 0,
            "fetched_at": now,
            "steps": [],
            "services": [],
            "institutions": [],
            "cards": [],
            "missing": [],
            "ai_summary": copy.deepcopy(APP_LLM_SUMMARY),
            "ai_public_payload": None,
            "safety_note": "보행만으로 질환·복지 위기·실제 서비스 이용을 확정하지 않습니다. 실제 이용 여부는 복지사가 확인합니다.",
            "notice": "모든 DEMO- 항목은 가상 시험 자료이며 실제 기관·제도·링크·문의처·자격이 아닙니다.",
        }

        # 승인된 실데이터가 없는 상태에서 real 요청이 오면 가상 자료를 붙이지 않고 확인 필요로 남긴다.
        if dataset == "real":
            base.update(
                {
                    "dataset": "real_unavailable",
                    "dataset_label": "실서비스 자료 없음 — 확인 필요",
                    "steps": [
                        _not_called_step(1, "service_search", "① 중앙·지자체 서비스 검색", "승인된 실서비스 자료·키가 없어 조회하지 않음 — 확인 필요"),
                        _not_called_step(2, "service_detail", "② 상세 조건·신청 방법·문의처", "검색 결과가 없어 상세 조회하지 않음 — 확인 필요"),
                        _not_called_step(3, "institutions", "③ 근처 제공기관·시설·급식소", "승인된 실서비스 자료가 없어 조회하지 않음 — 확인 필요"),
                    ],
                    "missing": ["① 서비스 검색", "② 상세", "③ 기관·시설·급식소"],
                }
            )
            return base

        # 가상 DEMO 자료는 서울 중구·식사 지원 시험에만 제공한다.
        supported = "중구" in region and ("식사" in keyword or "급식" in keyword or "도시락" in keyword)
        if not supported:
            base["steps"] = [
                {
                    "step": 1,
                    "key": "service_search",
                    "label": "① 중앙·지자체 서비스 검색",
                    "status": "empty",
                    "source_type": VIRTUAL_SOURCE_TYPE,
                    "source_label": VIRTUAL_SOURCE_LABEL,
                    "message": "가상 DEMO 자료는 서울 중구·식사 지원 시험만 제공합니다 — 조회 범위에서 찾지 못함",
                    "items": [],
                    "checked_at": now,
                },
                _not_called_step(2, "service_detail", "② 상세 조건·신청 방법·문의처", "검색 결과 0건으로 상세 조회 없음"),
                _not_called_step(3, "institutions", "③ 근처 제공기관·시설·급식소", "검색 결과 0건으로 기관 조회 없음"),
            ]
            base["missing"] = ["① 서비스 검색", "② 상세", "③ 기관·시설·급식소"]
            return base

        if scenario == "empty":
            base["upstream_calls"] = 1
            base["steps"] = [
                {
                    "step": 1,
                    "key": "service_search",
                    "label": "① 중앙·지자체 서비스 검색",
                    "status": "empty",
                    "source_type": VIRTUAL_SOURCE_TYPE,
                    "source_label": VIRTUAL_SOURCE_LABEL,
                    "message": "조회한 범위에서 식사 지원 서비스를 찾지 못함 (가상 0건 시험) — 확인 필요",
                    "items": [],
                    "checked_at": now,
                },
                _not_called_step(2, "service_detail", "② 상세 조건·신청 방법·문의처", "검색 결과 0건으로 상세 조회 없음"),
                _not_called_step(3, "institutions", "③ 근처 제공기관·시설·급식소", "검색 결과 0건으로 기관 조회 없음"),
            ]
            base["missing"] = ["① 서비스 검색 결과", "② 상세", "③ 기관·시설·급식소"]
            return base

        if scenario == "auth_fail":
            # 인증 실패는 한 번만 기록하고 재시도하지 않는다. 실패 결과도 캐시해 반복 호출을 막는다.
            base["upstream_calls"] = 1
            base["steps"] = [
                {
                    "step": 1,
                    "key": "service_search",
                    "label": "① 중앙·지자체 서비스 검색",
                    "status": "auth_fail",
                    "source_type": "none",
                    "source_label": REAL_SOURCE_LABEL,
                    "message": "인증 실패 — 확인 필요 (자동 재시도·반복 호출 없음)",
                    "items": [],
                    "checked_at": now,
                },
                _not_called_step(2, "service_detail", "② 상세 조건·신청 방법·문의처", "인증 실패로 호출하지 않음 — 확인 필요"),
                _not_called_step(3, "institutions", "③ 근처 제공기관·시설·급식소", "인증 실패로 호출하지 않음 — 확인 필요"),
            ]
            base["missing"] = ["① 서비스 검색(인증 실패)", "② 상세", "③ 기관·시설·급식소"]
            return base

        service = _service_card()
        institution = _institution_card()
        base["upstream_calls"] = 3

        # ① 서비스 검색
        base["steps"].append(
            {
                "step": 1,
                "key": "service_search",
                "label": "① 중앙·지자체 서비스 검색",
                "status": "ok",
                "source_type": VIRTUAL_SOURCE_TYPE,
                "source_label": VIRTUAL_SOURCE_LABEL,
                "message": "가상 서비스 1건 (실제 검색 결과 아님)",
                "items": [copy.deepcopy(service)],
                "checked_at": now,
            }
        )
        base["services"].append(copy.deepcopy(service))

        # ② 상세 조건·신청 방법·문의처
        if scenario == "missing_detail":
            base["steps"].append(
                {
                    "step": 2,
                    "key": "service_detail",
                    "label": "② 상세 조건·신청 방법·문의처",
                    "status": "missing",
                    "source_type": VIRTUAL_SOURCE_TYPE,
                    "source_label": VIRTUAL_SOURCE_LABEL,
                    "message": "상세 조회 결과 누락 — 확인 필요 (가상 상세를 다른 출처로 채우지 않음)",
                    "items": [],
                    "checked_at": now,
                }
            )
            base["missing"].append("② 상세 조건·신청 방법·문의처")
        else:
            detail = copy.deepcopy(service)
            detail["detail_checked"] = True
            detail["detail_note"] = "가상 상세 조회 시험 — 실제 지원 자격·신청 방법·문의처는 제공되지 않음(확인 필요)"
            base["steps"].append(
                {
                    "step": 2,
                    "key": "service_detail",
                    "label": "② 상세 조건·신청 방법·문의처",
                    "status": "ok",
                    "source_type": VIRTUAL_SOURCE_TYPE,
                    "source_label": VIRTUAL_SOURCE_LABEL,
                    "message": "가상 상세 1건 — 자격·신청 방법·문의처는 확인 필요",
                    "items": [detail],
                    "checked_at": now,
                }
            )
            # 목록의 ID와 같은 서비스만 묶는다.
            base["services"] = [detail]

        # ③ 근처 제공기관·시설·급식소
        if scenario == "partial":
            base["steps"].append(
                {
                    "step": 3,
                    "key": "institutions",
                    "label": "③ 근처 제공기관·시설·급식소",
                    "status": "missing",
                    "source_type": "none",
                    "source_label": REAL_SOURCE_LABEL,
                    "message": "기관 조회 실패 — 확인 필요 (서비스 검색·상세 출처는 유지)",
                    "items": [],
                    "checked_at": now,
                }
            )
            base["missing"].append("③ 근처 제공기관·시설·급식소")
        else:
            base["steps"].append(
                {
                    "step": 3,
                    "key": "institutions",
                    "label": "③ 근처 제공기관·시설·급식소",
                    "status": "ok",
                    "source_type": VIRTUAL_SOURCE_TYPE,
                    "source_label": VIRTUAL_SOURCE_LABEL,
                    "message": "가상 제공기관 1건 (실제 기관·시설·급식소 아님)",
                    "items": [copy.deepcopy(institution)],
                    "checked_at": now,
                }
            )
            base["institutions"].append(copy.deepcopy(institution))

        # 카드 평탄화(서비스 카드 + 기관 카드). 상세 누락이어도 목록의 서비스 카드는 유지.
        cards: list[dict[str, Any]] = []
        for svc in base["services"]:
            cards.append(svc)
        for inst in base["institutions"]:
            cards.append(inst)
        base["cards"] = cards
        # 공개 결과만 LLM 입력 후보로 생성(실제 호출 없음).
        base["ai_public_payload"] = _public_result(base)
        return base
