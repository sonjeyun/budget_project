"""사용자에게 '원인 + 해결 힌트'로 보여 줄 예외들."""

from __future__ import annotations


class AppError(Exception):
    """예상할 수 있는 오류. 원인(message)과 해결 힌트(hint)를 함께 가진다."""

    def __init__(self, message: str, hint: str = "") -> None:
        super().__init__(message)
        self.message = message
        self.hint = hint


class ValidationError(AppError):
    """입력값이 규칙에 맞지 않을 때."""


class NotFoundError(AppError):
    """요청한 데이터가 없을 때."""
