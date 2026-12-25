"""저장소 계층: JSONL 파일 읽기/쓰기만 담당한다.

JSONL은 한 줄이 JSON 하나인 형식이라, 한 줄씩 읽는 제너레이터와 잘 맞는다.
"""

from __future__ import annotations

import json
import os
import sys
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from dataclasses import asdict
from pathlib import Path
from typing import Any, TextIO

from .errors import AppError, NotFoundError
from .models import (
    Transaction,
    make_id,
    parse_amount,
    parse_category,
    parse_month,
)


@contextmanager
def atomic_writer(path: Path) -> Iterator[TextIO]:
    """임시 파일에 다 쓴 뒤 원본과 한 번에 교체한다(원자적 교체).

    쓰는 도중 오류가 나면 임시 파일만 지우므로 원본은 그대로 남는다.
    """
    temp = path.with_name(path.name + ".tmp")
    try:
        with open(
            temp, "w", encoding="utf-8", errors="surrogateescape", newline=""
        ) as file:
            yield file
            file.flush()
            os.fsync(file.fileno())  # 운영체제 버퍼에 있는 내용까지 디스크에 기록
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


class JsonlFile:
    """JSONL 파일 하나를 다루는 공통 도구."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._warned: set[int] = set()

    def ensure(self) -> bool:
        """파일이 없으면 만든다. 새로 만들었으면 True."""
        if self.path.exists():
            return False
        self.path.touch()
        return True

    def lines(self) -> Iterator[str]:
        """파일을 한 줄씩 내보내는 제너레이터. 메모리에는 항상 한 줄만 있다."""
        # surrogateescape: 깨진 글자가 있어도 멈추지 않고 원래 바이트를 보존한다.
        with open(
            self.path, encoding="utf-8", errors="surrogateescape", newline="\n"
        ) as file:
            for line in file:
                if line.strip():
                    yield line if line.endswith("\n") else line + "\n"

    def parsed(
        self, convert: Callable[[dict[str, Any]], Any]
    ) -> Iterator[tuple[str, Any]]:
        """(원본 줄, 변환된 값)을 내보낸다. 손상된 줄은 경고하고 값 자리에 None."""
        for number, line in enumerate(self.lines(), start=1):
            try:
                value = convert(json.loads(line))
            except (ValueError, KeyError, TypeError, AttributeError, AppError):
                value = None
                if number not in self._warned:
                    self._warned.add(number)
                    print(
                        f"[경고] {self.path.name}의 {number}번째 기록이 손상되어 "
                        "건너뜁니다. (원본 줄은 지우지 않습니다)",
                        file=sys.stderr,
                    )
            yield line, value

    def append(self, record: dict[str, Any]) -> None:
        """맨 끝에 한 줄만 추가한다."""
        with open(self.path, "ab+") as file:
            # 이전 실행이 쓰다가 중단돼 줄바꿈이 없으면, 새 줄이 붙지 않게 먼저 넣는다.
            if file.seek(0, os.SEEK_END) > 0:
                file.seek(-1, os.SEEK_END)
                if file.read(1) != b"\n":
                    file.write(b"\n")
            file.write(to_line(record).encode("utf-8", errors="surrogateescape"))
            file.flush()
            os.fsync(file.fileno())


def to_line(record: dict[str, Any]) -> str:
    return json.dumps(record, ensure_ascii=False) + "\n"


class TransactionRepository:
    """transactions.jsonl"""

    def __init__(self, data_dir: Path) -> None:
        self.file = JsonlFile(data_dir / "transactions.jsonl")

    def stream(self) -> Iterator[Transaction]:
        """거래를 한 건씩 내보내는 제너레이터."""
        for _, tx in self.file.parsed(Transaction.from_dict):
            if tx is not None:
                yield tx

    def next_number(self) -> int:
        return max((tx.number for tx in self.stream()), default=0) + 1

    def add(self, tx: Transaction) -> None:
        self.file.append(asdict(tx))

    def add_many(self, drafts: Iterable[Transaction]) -> int:
        """여러 건을 한 번에 추가한다. 중간에 실패하면 한 건도 반영되지 않는다."""
        number = first = self.next_number()
        with atomic_writer(self.file.path) as out:
            out.writelines(self.file.lines())
            for draft in drafts:
                out.write(to_line({**asdict(draft), "id": make_id(number)}))
                number += 1
        return number - first

    def rewrite(
        self,
        transaction_id: str,
        change: Callable[[Transaction], Transaction | None],
    ) -> Transaction:
        """id가 같은 거래만 바꿔 파일을 다시 쓴다. change가 None을 주면 삭제.

        바뀌기 전의 거래를 돌려준다.
        """
        found: Transaction | None = None
        with atomic_writer(self.file.path) as out:
            for line, tx in self.file.parsed(Transaction.from_dict):
                if tx is None or tx.id != transaction_id:
                    out.write(line)  # 상관없는 줄(손상된 줄 포함)은 그대로 복사
                    continue
                found = tx
                changed = change(tx)
                if changed is not None:
                    out.write(to_line(asdict(changed)))
            if found is None:
                # with 안에서 예외가 나므로 원본은 교체되지 않는다.
                raise NotFoundError(
                    f"없는 데이터입니다: id={transaction_id}",
                    "list 또는 search 명령으로 id를 확인하세요.",
                )
        return found


class CategoryStore:
    """categories.jsonl"""

    def __init__(self, data_dir: Path) -> None:
        self.file = JsonlFile(data_dir / "categories.jsonl")

    def stream(self) -> Iterator[str]:
        for _, name in self.file.parsed(lambda raw: parse_category(raw["name"])):
            if name is not None:
                yield name

    def add(self, name: str) -> None:
        self.file.append({"name": name})

    def remove(self, name: str) -> None:
        with atomic_writer(self.file.path) as out:
            for line, saved in self.file.parsed(
                lambda raw: parse_category(raw["name"])
            ):
                if saved != name:
                    out.write(line)


class BudgetStore:
    """budgets.jsonl"""

    def __init__(self, data_dir: Path) -> None:
        self.file = JsonlFile(data_dir / "budgets.jsonl")

    @staticmethod
    def _convert(raw: dict[str, Any]) -> tuple[str, int]:
        return parse_month(raw["month"]), parse_amount(str(raw["amount"]))

    def stream(self) -> Iterator[tuple[str, int]]:
        for _, budget in self.file.parsed(self._convert):
            if budget is not None:
                yield budget

    def get(self, month: str) -> int | None:
        return next((amount for m, amount in self.stream() if m == month), None)

    def set(self, month: str, amount: int) -> None:
        """같은 달의 예산이 이미 있으면 새 금액으로 바꾼다."""
        with atomic_writer(self.file.path) as out:
            for line, budget in self.file.parsed(self._convert):
                if budget is None or budget[0] != month:
                    out.write(line)
            out.write(to_line({"month": month, "amount": amount}))
