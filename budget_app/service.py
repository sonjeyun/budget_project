"""서비스 계층: 가계부의 규칙과 계산.

화면 출력(print)이나 입력(input)은 하지 않고, 결과를 값으로 돌려준다.
"""

from __future__ import annotations

import csv
import heapq
from collections import Counter
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path
from typing import Any

from .decorators import log_execution
from .errors import AppError, NotFoundError, ValidationError
from .models import (
    INCOME,
    ImportResult,
    MonthlySummary,
    Transaction,
    TransactionFilter,
    make_id,
    parse_amount,
    parse_category,
    parse_date,
    parse_tags,
    parse_type,
)
from .repository import (
    BudgetStore,
    CategoryStore,
    TransactionRepository,
    atomic_writer,
)

DEFAULT_CATEGORIES = ("food", "transport", "rent", "salary", "etc")
CSV_COLUMNS = ("date", "type", "category", "amount", "memo", "tags")
REQUIRED_COLUMNS = CSV_COLUMNS[:4]
MAX_REASONS = 10


class BudgetService:
    def __init__(self, data_dir: Path) -> None:
        self.data_dir = data_dir
        self.transactions = TransactionRepository(data_dir)
        self.categories = CategoryStore(data_dir)
        self.budgets = BudgetStore(data_dir)

    def initialize(self) -> bool:
        """없는 저장 파일을 만들고, 카테고리가 비어 있으면 기본값을 넣는다."""
        files = (self.transactions.file, self.categories.file, self.budgets.file)
        created = [file.ensure() for file in files]
        if self.categories.file.path.stat().st_size == 0:
            for name in DEFAULT_CATEGORIES:
                self.categories.add(name)
        return any(created)

    # ---------- 거래 ----------

    @log_execution
    def add(
        self,
        date: str,
        type: str,
        category: str,
        amount: int,
        memo: str = "",
        tags: list[str] | None = None,
    ) -> Transaction:
        self.require_category(category)
        tx = Transaction(
            id=make_id(self.transactions.next_number()),
            type=type,
            date=date,
            amount=amount,
            category=category,
            memo=memo,
            tags=tags or [],
        )
        self.transactions.add(tx)
        return tx

    def stream(self, condition: TransactionFilter) -> Iterator[Transaction]:
        """조건에 맞는 거래만 한 건씩 흘려보내는 제너레이터."""
        for tx in self.transactions.stream():
            if condition.matches(tx):
                yield tx

    @log_execution
    def latest(self, condition: TransactionFilter, limit: int) -> list[Transaction]:
        """조건에 맞는 거래 중 최신 limit건.

        전체를 정렬하면 모두 메모리에 올려야 한다. nlargest는 제너레이터를
        한 건씩 소비하면서 '지금까지의 최신 limit건'만 기억한다.
        """
        return heapq.nlargest(
            limit, self.stream(condition), key=lambda tx: tx.sort_key
        )

    @log_execution
    def update(self, transaction_id: str, changes: dict[str, Any]) -> Transaction:
        if not changes:
            raise ValidationError(
                "수정할 항목이 없습니다.",
                "예: update --id TX-000001 --amount 5000",
            )
        if "category" in changes:
            self.require_category(changes["category"])
        before = self.transactions.rewrite(
            transaction_id, lambda tx: replace(tx, **changes)
        )
        return replace(before, **changes)

    @log_execution
    def delete(self, transaction_id: str) -> Transaction:
        return self.transactions.rewrite(transaction_id, lambda tx: None)

    # ---------- 요약과 예산 ----------

    @log_execution
    def summarize(self, month: str, top: int) -> MonthlySummary:
        count = income = 0
        expenses: Counter[str] = Counter()
        for tx in self.stream(TransactionFilter(month=month)):
            count += 1
            if tx.type == INCOME:
                income += tx.amount
            else:
                expenses[tx.category] += tx.amount
        return MonthlySummary(
            month=month,
            count=count,
            income=income,
            expense=sum(expenses.values()),
            top_expenses=expenses.most_common(top),
            budget=self.budgets.get(month),
        )

    @log_execution
    def set_budget(self, month: str, amount: int) -> None:
        self.budgets.set(month, amount)

    def list_budgets(self) -> list[tuple[str, int]]:
        return sorted(self.budgets.stream())

    # ---------- 카테고리 ----------

    def list_categories(self) -> list[str]:
        return list(self.categories.stream())

    def require_category(self, name: str) -> None:
        names = self.list_categories()
        if name not in names:
            raise NotFoundError(
                f"등록되지 않은 카테고리입니다: {name}",
                f"등록된 카테고리: {', '.join(names)} "
                "(추가하려면 category add)",
            )

    @log_execution
    def add_category(self, name: str) -> None:
        if name in self.list_categories():
            raise ValidationError(
                f"이미 등록된 카테고리입니다: {name}",
                "category list 명령으로 목록을 확인하세요.",
            )
        self.categories.add(name)

    @log_execution
    def remove_category(self, name: str) -> None:
        self.require_category(name)
        used = sum(1 for _ in self.stream(TransactionFilter(category=name)))
        if used:
            raise ValidationError(
                f"'{name}' 카테고리는 거래 {used}건에서 사용 중이라 삭제할 수 없습니다.",
                f"search --category \"{name}\" 로 찾아 update로 카테고리를 먼저 바꾸세요.",
            )
        self.categories.remove(name)

    # ---------- CSV ----------

    @log_execution
    def import_csv(self, path: Path) -> ImportResult:
        """올바른 줄만 등록하고, 잘못된 줄은 이유와 함께 건너뛴다."""
        result = ImportResult()
        result.imported = self.transactions.add_many(self._read_csv(path, result))
        return result

    def _read_csv(self, path: Path, result: ImportResult) -> Iterator[Transaction]:
        categories = set(self.list_categories())
        try:
            # utf-8-sig: 엑셀이 파일 맨 앞에 붙이는 BOM 표시가 있어도 읽을 수 있다.
            with open(path, encoding="utf-8-sig", newline="") as file:
                reader = csv.DictReader(file)
                missing = [
                    name
                    for name in REQUIRED_COLUMNS
                    if name not in (reader.fieldnames or [])
                ]
                if missing:
                    raise ValidationError(
                        f"CSV에 필수 컬럼이 없습니다: {', '.join(missing)}",
                        f"첫 줄(헤더) 예: {','.join(CSV_COLUMNS)}",
                    )
                for row in reader:
                    try:
                        yield self._row_to_transaction(row, categories)
                    except ValidationError as error:
                        result.skipped += 1
                        if len(result.reasons) < MAX_REASONS:
                            result.reasons.append(
                                f"{reader.line_num}번째 줄: {error.message}"
                            )
        except UnicodeDecodeError:
            raise AppError(
                "CSV 파일이 UTF-8 형식이 아닙니다.",
                "엑셀에서는 'CSV UTF-8(쉼표로 분리)' 형식으로 저장하세요.",
            ) from None
        except csv.Error as error:
            raise AppError(
                f"CSV 형식을 읽을 수 없습니다: {error}", "파일 내용을 확인하세요."
            ) from None

    @staticmethod
    def _row_to_transaction(
        row: dict[str, str | None], categories: set[str]
    ) -> Transaction:
        if None in row:
            raise ValidationError("컬럼 수가 헤더보다 많습니다.")
        category = parse_category(row["category"] or "")
        if category not in categories:
            raise ValidationError(f"등록되지 않은 카테고리입니다: {category}")
        return Transaction(
            id="",  # 실제 id는 저장소가 저장하면서 붙인다.
            date=parse_date(row["date"] or ""),
            type=parse_type(row["type"] or ""),
            category=category,
            amount=parse_amount(row["amount"] or ""),
            memo=(row.get("memo") or "").strip(),
            tags=parse_tags(row.get("tags") or ""),
        )

    @log_execution
    def export_csv(self, path: Path, condition: TransactionFilter) -> int:
        if path.resolve().parent == self.data_dir.resolve():
            raise ValidationError(
                "저장 폴더 안으로는 내보낼 수 없습니다.",
                "원본 데이터를 덮어쓰지 않도록 다른 위치를 지정하세요. 예: --out export.csv",
            )
        count = 0
        with atomic_writer(path) as file:
            writer = csv.writer(file)
            writer.writerow(CSV_COLUMNS)
            for tx in self.stream(condition):
                writer.writerow(
                    (tx.date, tx.type, tx.category, tx.amount, tx.memo,
                     ",".join(tx.tags))
                )
                count += 1
        return count
