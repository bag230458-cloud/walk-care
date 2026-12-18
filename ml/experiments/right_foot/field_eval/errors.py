"""field_eval 공통 예외."""
from __future__ import annotations


class FieldValidationError(ValueError):
    """입력 양식·메타데이터·분리 규칙 위반. CLI에서 종료 코드 2로 변환한다."""

    def __init__(self, message: str, code: str = "invalid_field_eval_input"):
        super().__init__(message)
        self.message = message
        self.code = code
