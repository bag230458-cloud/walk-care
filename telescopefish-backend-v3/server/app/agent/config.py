from __future__ import annotations

import json
import os
import re
from functools import lru_cache
from pathlib import Path

PACKAGE_ROOT = Path(__file__).resolve().parents[3]
RULES_PATH = PACKAGE_ROOT / "data" / "service-matching.json"

OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"
BANNED_PHRASES = [
    "받을 수 있습니다",
    "받으실 수 있",
    "대상입니다",
    "자격이 됩니다",
    "해당됩니다",
    "낙상",
    "진단",
    "위험군",
]
PHONE_RE = re.compile(r"(?<!\d)0\d{1,2}[-.\s]?\d{3,4}[-.\s]?\d{4}(?!\d)")
RRN_RE = re.compile(r"(?<!\d)\d{6}[-\s]?[1-8]\d{6}(?!\d)")

DEFAULT_FACTS = {"ltc_grade": "unknown", "lives_alone": "unknown", "low_income": "unknown"}
EXTENDED_FACTS = ("meal_difficulty", "outing_difficulty", "loneliness")
CONTEXT_QUESTIONS = {
    "meal_difficulty": "식사 준비나 식사에 어려움이 있는지",
    "outing_difficulty": "외출이나 이동에 어려움이 있는지",
    "loneliness": "외로움이나 고립감을 느끼는지",
}


@lru_cache(maxsize=1)
def load_rules() -> dict:
    return json.loads(RULES_PATH.read_text(encoding="utf-8"))


def llm_settings() -> dict:
    def _deadline() -> float:
        raw = os.environ.get("LLM_DEADLINE_S", "18").strip() or "18"
        try:
            return max(0.01, float(raw))
        except ValueError:
            return 18.0

    return {
        "api_key": os.environ.get("OPENROUTER_API_KEY", "").strip(),
        "model": os.environ.get("AGENT_MODEL", "").strip(),
        "deadline_s": _deadline(),
    }


def has_phone_or_rrn(text: str | None) -> bool:
    if not text:
        return False
    return bool(PHONE_RE.search(text) or RRN_RE.search(text))


def mask_sensitive(text: str | None) -> str | None:
    if text is None:
        return None
    return RRN_RE.sub("[가림]", PHONE_RE.sub("[가림]", text))


def split_sentences(text: str) -> list[str]:
    parts = re.split(r"(?<=[.!?])\s+|\n+", text)
    return [part.strip() for part in parts if part and part.strip()]


def filter_banned_sentences(text: str | None) -> str | None:
    if not text:
        return None
    kept = [sentence for sentence in split_sentences(text) if not any(phrase in sentence for phrase in BANNED_PHRASES)]
    return " ".join(kept).strip() or None


def age_band(birth_year: int | None) -> str | None:
    if birth_year is None:
        return None
    from app.core.time import now_kst

    age = now_kst().year - int(birth_year)
    if age < 10:
        return "10세 미만"
    tens = (age // 10) * 10
    return f"{tens}대" if age < 100 else "100세 이상"
