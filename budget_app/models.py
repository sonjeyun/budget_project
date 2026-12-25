"""모델 계층: 데이터의 모양과 입력값 검증 규칙.

파일이나 화면에 대해서는 전혀 모른다.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from .errors import ValidationError

INCOME = "income"
EXPENSE = "expense"
ID_PATTERN = re.compile(r"TX-([0-9]+)")


# ---------- 검증 함수: 문자열을 받아 올바른 값으로 돌려주거나 ValidationError ----------

def parse_date(text: str) -> str:
    text = text.strip()
    try:
        # 정규식은 모양(2024-01-15)을, fromisoformat은 실제 있는 날짜인지를 검사한다.
        if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", text):
            raise ValueError
        date.fromisoformat(text)
    except ValueError:
        raise ValidationError(
            "날짜 형식이 올바르지 않습니다 (YYYY-MM-DD).", "예: 2024-01-15"
        ) from None
    return text


def parse_month(text: str) -> str:
    text = text.strip()
    try:
        parse_date(f"{text}-01")
    except ValidationError:
        raise ValidationError(
            "월 형식이 올바르지 않습니다 (YYYY-MM).", "예: 2024-01"
        ) from None
    return text


def parse_type(text: str) -> str:
    text = text.strip().lower()
    if text not in (INCOME, EXPENSE):
        raise ValidationError(
            f"허용되지 않은 타입입니다: {text or '(빈 값)'}",
            "income(수입) 또는 expense(지출)를 입력하세요.",
        )
    return text


def parse_amount(text: str) -> int:
    text = text.strip()
    if not re.fullmatch(r"[0-9]{1,15}", text) or int(text) == 0:
        raise ValidationError(
            "금액은 0보다 큰 정수여야 합니다 (최대 15자리).",
            "쉼표나 '원' 없이 숫자만 입력하세요. 예: 15000",
        )
    return int(text)


def parse_category(text: str) -> str:
    text = text.strip()
    if not text:
        raise ValidationError("카테고리명이 비어 있습니다.", "예: food")
    return text


def parse_tags(text: str) -> list[str]:
    """'점심, 회사, 점심' -> ['점심', '회사'] (공백과 중복 제거)"""
    tags = (tag.strip() for tag in text.split(","))
    return list(dict.fromkeys(tag for tag in tags if tag))


# ---------- 데이터 구조 ----------

@dataclass(frozen=True)
class Transaction:
    """거래 한 건. frozen=True라서 만든 뒤에는 값이 몰래 바뀌지 않는다."""

    id: str
    type: str
    date: str
    amount: int
    category: str
    memo: str = ""
    tags: list[str] = field(default_factory=list)

    @property
    def number(self) -> int:
        """TX-000012 -> 12"""
        return id_number(self.id)

    @property
    def sort_key(self) -> tuple[str, int]:
        """최신순 기준: 날짜가 우선이고, 같은 날이면 나중에 등록한 것이 최신."""
        return (self.date, self.number)

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> Transaction:
        """파일에서 읽은 dict를 검증하면서 Transaction으로 바꾼다."""
        id_number(raw["id"])
        return cls(
            id=raw["id"],
            type=parse_type(raw["type"]),
            date=parse_date(raw["date"]),
            amount=parse_amount(str(raw["amount"])),
            category=parse_category(raw["category"]),
            memo=str(raw.get("memo", "")),
            tags=[str(tag) for tag in raw.get("tags", [])],
        )


def id_number(transaction_id: str) -> int:
    match = ID_PATTERN.fullmatch(transaction_id)
    if match is None:
        raise ValidationError(
            f"id 형식이 올바르지 않습니다: {transaction_id}", "예: TX-000012"
        )
    return int(match.group(1))


def make_id(number: int) -> str:
    return f"TX-{number:06d}"


@dataclass(frozen=True)
class TransactionFilter:
    """검색/내보내기 조건. None인 조건은 검사하지 않는다."""

    month: str | None = None
    from_date: str | None = None
    to_date: str | None = None
    category: str | None = None
    type: str | None = None
    keyword: str | None = None
    tag: str | None = None

    def __post_init__(self) -> None:
        if self.from_date and self.to_date and self.from_date > self.to_date:
            raise ValidationError(
                "시작일이 종료일보다 늦습니다.", "--from 과 --to 값을 확인하세요."
            )

    def matches(self, tx: Transaction) -> bool:
        # YYYY-MM-DD 문자열은 사전순 비교 결과가 날짜순과 같다.
        return (
            (self.month is None or tx.date.startswith(self.month))
            and (self.from_date is None or tx.date >= self.from_date)
            and (self.to_date is None or tx.date <= self.to_date)
            and (self.category is None or tx.category == self.category)
            and (self.type is None or tx.type == self.type)
            and (self.keyword is None or self.keyword.lower() in tx.memo.lower())
            and (self.tag is None or self.tag in tx.tags)
        )


@dataclass(frozen=True)
class MonthlySummary:
    month: str
    count: int
    income: int
    expense: int
    top_expenses: list[tuple[str, int]]
    budget: int | None

    @property
    def balance(self) -> int:
        return self.income - self.expense


@dataclass
class ImportResult:
    imported: int = 0
    skipped: int = 0
    reasons: list[str] = field(default_factory=list)
