"""CLI 계층: 명령어 해석, 사용자 입력, 화면 출력.

계산이나 파일 저장은 직접 하지 않고 BudgetService에 맡긴다.
"""

from __future__ import annotations

import argparse
import logging
import sys
from collections.abc import Callable
from datetime import date
from pathlib import Path
from typing import Any, NoReturn, TypeVar

from .decorators import handle_errors, logger, print_error
from .errors import AppError, ValidationError
from .models import (
    Transaction,
    TransactionFilter,
    parse_amount,
    parse_category,
    parse_date,
    parse_month,
    parse_tags,
    parse_type,
)
from .service import BudgetService

T = TypeVar("T")


# ---------- 명령어 정의 ----------

class KoreanParser(argparse.ArgumentParser):
    """argparse의 영어 오류를 '원인 + 힌트' 형식으로 바꾼 파서."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        # --lim 같은 줄임말을 막아 옵션 표기를 하나로 통일한다.
        kwargs.setdefault("allow_abbrev", False)
        super().__init__(*args, **kwargs)

    def error(self, message: str) -> NoReturn:
        for english, korean in (
            ("the following arguments are required:", "필수 항목이 빠졌습니다:"),
            ("unrecognized arguments:", "알 수 없는 옵션입니다:"),
            ("expected one argument", "값이 필요합니다"),
            ("invalid choice:", "없는 명령입니다:"),
            ("choose from", "사용 가능:"),
            ("argument ", ""),
        ):
            message = message.replace(english, korean)
        print_error(message, f"사용 방법: {self.prog} --help")
        raise SystemExit(2)


def checked(parse: Callable[[str], T]) -> Callable[[str], T]:
    """검증 함수를 argparse의 type으로 쓸 수 있게 바꾼다."""

    def convert(text: str) -> T:
        try:
            return parse(text)
        except ValidationError as error:
            raise argparse.ArgumentTypeError(
                f"{error.message} {error.hint}"
            ) from None

    return convert


def parse_count(text: str) -> int:
    if not (text.isascii() and text.isdigit() and int(text) > 0):
        raise ValidationError("1 이상의 정수를 입력하세요.")
    return int(text)


def build_parser() -> argparse.ArgumentParser:
    # 모든 명령에서 쓰는 공통 옵션. 명령 앞과 뒤 어디에 적어도 된다.
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument(
        "--data-dir", type=Path, default=argparse.SUPPRESS, metavar="폴더",
        help="저장 폴더 (기본값: ./data)",
    )

    parser = KoreanParser(
        prog="python -m budget_app", description="콘솔 가계부", parents=[common]
    )
    commands = parser.add_subparsers(dest="command", required=True, metavar="명령")

    def command(
        group: Any, name: str, help_text: str, run: Callable[..., None]
    ) -> argparse.ArgumentParser:
        sub = group.add_parser(
            name, help=help_text, description=help_text, parents=[common]
        )
        sub.set_defaults(run=run)
        return sub

    month = {"type": checked(parse_month), "metavar": "YYYY-MM"}
    day = {"type": checked(parse_date), "metavar": "YYYY-MM-DD"}
    amount = {"type": checked(parse_amount), "metavar": "금액"}
    kind = {"type": checked(parse_type), "metavar": "income|expense"}
    count = {"type": checked(parse_count), "metavar": "N"}

    command(commands, "add", "거래 추가 (대화형)", run_add)

    sub = command(commands, "list", "거래 목록 (최신순)", run_list)
    sub.add_argument("--limit", default=10, help="출력 건수 (기본값: 10)", **count)

    sub = command(commands, "search", "거래 검색 (최신순)", run_search)
    # from은 파이썬 예약어라 args.from으로 쓸 수 없어서 dest로 이름을 바꾼다.
    sub.add_argument("--from", dest="from_date", help="시작일 (포함)", **day)
    sub.add_argument("--to", dest="to_date", help="종료일 (포함)", **day)
    sub.add_argument("--category", metavar="이름", help="카테고리")
    sub.add_argument("--type", help="거래 타입", **kind)
    sub.add_argument("--q", metavar="키워드", help="메모에 포함된 글자")
    sub.add_argument("--tag", metavar="태그", help="태그 (정확히 일치)")
    sub.add_argument("--limit", default=50, help="출력 건수 (기본값: 50)", **count)

    sub = command(commands, "summary", "월별 요약", run_summary)
    sub.add_argument("--month", required=True, help="요약할 달", **month)
    sub.add_argument(
        "--top", default=5, help="지출 상위 카테고리 수 (기본값: 5)", **count
    )

    budget = commands.add_parser("budget", help="예산 설정/조회")
    actions = budget.add_subparsers(dest="action", required=True, metavar="동작")
    sub = command(actions, "set", "월 예산 설정", run_budget_set)
    sub.add_argument("--month", required=True, help="예산을 정할 달", **month)
    sub.add_argument("--amount", required=True, help="예산 금액", **amount)
    command(actions, "list", "예산 목록", run_budget_list)

    category = commands.add_parser("category", help="카테고리 관리")
    actions = category.add_subparsers(dest="action", required=True, metavar="동작")
    command(actions, "add", "카테고리 추가 (대화형)", run_category_add)
    command(actions, "list", "카테고리 목록", run_category_list)
    command(actions, "remove", "카테고리 삭제 (대화형)", run_category_remove)

    sub = command(commands, "update", "거래 수정 (옵션 방식)", run_update)
    sub.add_argument("--id", required=True, metavar="ID", help="예: TX-000001")
    # default=SUPPRESS: 사용자가 적은 옵션만 args에 들어온다.
    only_given = {"default": argparse.SUPPRESS}
    sub.add_argument("--date", help="날짜", **day, **only_given)
    sub.add_argument("--type", help="거래 타입", **kind, **only_given)
    sub.add_argument("--category", metavar="이름", help="카테고리", **only_given)
    sub.add_argument("--amount", help="금액", **amount, **only_given)
    sub.add_argument("--memo", metavar="메모", help='메모 (""이면 비움)', **only_given)
    sub.add_argument(
        "--tags", type=parse_tags, metavar="태그",
        help='쉼표로 구분 (""이면 비움)', **only_given,
    )

    sub = command(commands, "delete", "거래 삭제", run_delete)
    sub.add_argument("--id", required=True, metavar="ID", help="예: TX-000001")

    sub = command(commands, "import", "CSV 가져오기", run_import)
    sub.add_argument(
        "--from", dest="source", type=Path, required=True, metavar="CSV",
        help="가져올 파일",
    )

    sub = command(commands, "export", "CSV 내보내기 (기간 조건 필수)", run_export)
    sub.add_argument(
        "--out", type=Path, required=True, metavar="CSV", help="저장할 파일"
    )
    sub.add_argument("--month", help="내보낼 달", **month)
    sub.add_argument("--from", dest="from_date", help="시작일 (포함)", **day)
    sub.add_argument("--to", dest="to_date", help="종료일 (포함)", **day)

    return parser


# ---------- 입력과 출력 도우미 ----------

def ask(prompt: str, parse: Callable[[str], T]) -> T:
    """올바른 값이 들어올 때까지 다시 묻는다."""
    while True:
        try:
            return parse(input(prompt))
        except AppError as error:
            print_error(error.message, error.hint)


def ask_date() -> str:
    """미래 날짜는 막지 않고, 오타가 아닌지 확인만 받는다."""
    while True:
        text = ask("날짜(YYYY-MM-DD): ", parse_date)
        if text <= date.today().isoformat():
            return text
        answer = input("[안내] 미래 날짜입니다. 계속할까요? (y/N): ")
        if answer.strip().lower() == "y":
            return text


def ask_category(service: BudgetService) -> str:
    while True:
        name = ask("카테고리: ", parse_category)
        try:
            service.require_category(name)
            return name
        except AppError as error:
            print_error(error.message, error.hint)
        if input(f"'{name}'을(를) 새로 등록할까요? (y/N): ").strip().lower() == "y":
            service.add_category(name)
            return name


def format_transaction(tx: Transaction) -> str:
    text = (
        f"{tx.id} | {tx.date} | {tx.type:<7} | {tx.category} | "
        f"{tx.amount} | {tx.memo}"
    )
    return f"{text} | {' '.join('#' + tag for tag in tx.tags)}" if tx.tags else text


def print_latest(
    service: BudgetService, condition: TransactionFilter, limit: int
) -> None:
    # 한 건 더 요청해 보면, 전체를 세지 않고도 남은 거래가 있는지 알 수 있다.
    found = service.latest(condition, limit + 1)
    if not found:
        print("데이터 없음")
    for tx in found[:limit]:
        print(format_transaction(tx))
    if len(found) > limit:
        print(f"... 최신 {limit}건만 표시했습니다. 더 보려면 --limit 값을 늘리세요.")


# ---------- 명령 실행 ----------

def run_add(service: BudgetService, args: argparse.Namespace) -> None:
    tx = service.add(
        date=ask_date(),
        type=ask("타입(income/expense): ", parse_type),
        category=ask_category(service),
        amount=ask("금액(양수): ", parse_amount),
        memo=input("메모(선택): ").strip(),
        tags=ask("태그(쉼표로 구분, 없으면 엔터): ", parse_tags),
    )
    print(f"[저장 완료] id={tx.id}")


def run_list(service: BudgetService, args: argparse.Namespace) -> None:
    print_latest(service, TransactionFilter(), args.limit)


def run_search(service: BudgetService, args: argparse.Namespace) -> None:
    condition = TransactionFilter(
        from_date=args.from_date,
        to_date=args.to_date,
        category=args.category,
        type=args.type,
        keyword=args.q,
        tag=args.tag,
    )
    print_latest(service, condition, args.limit)


def run_summary(service: BudgetService, args: argparse.Namespace) -> None:
    summary = service.summarize(args.month, args.top)
    if summary.count == 0:
        print(f"{summary.month}: 데이터 없음")
    else:
        print(f"총 수입: {summary.income}원")
        print(f"총 지출: {summary.expense}원")
        print(f"잔액: {summary.balance}원")

    if summary.budget is not None:
        rate = summary.expense / summary.budget * 100
        print(f"예산: {summary.budget}원 (사용률 {rate:.1f}%)")
        if summary.expense > summary.budget:
            over = summary.expense - summary.budget
            print(f"[경고] 예산을 {over}원 초과했습니다!")

    if summary.top_expenses:
        print(f"\n지출 TOP {args.top}")
        for rank, (category, total) in enumerate(summary.top_expenses, start=1):
            print(f"{rank}) {category} {total}원")


def run_budget_set(service: BudgetService, args: argparse.Namespace) -> None:
    service.set_budget(args.month, args.amount)
    print(f"[저장 완료] {args.month} 예산 {args.amount}원")


def run_budget_list(service: BudgetService, args: argparse.Namespace) -> None:
    budgets = service.list_budgets()
    if not budgets:
        print("데이터 없음")
    for month, amount in budgets:
        print(f"{month} | {amount}원")


def run_category_add(service: BudgetService, args: argparse.Namespace) -> None:
    name = ask("카테고리명: ", parse_category)
    service.add_category(name)
    print(f"[저장 완료] category={name}")


def run_category_list(service: BudgetService, args: argparse.Namespace) -> None:
    for name in service.list_categories():
        print(f"- {name}")


def run_category_remove(service: BudgetService, args: argparse.Namespace) -> None:
    name = ask("삭제할 카테고리명: ", parse_category)
    service.remove_category(name)
    print(f"[삭제 완료] category={name}")


def run_update(service: BudgetService, args: argparse.Namespace) -> None:
    fields = ("date", "type", "category", "amount", "memo", "tags")
    changes = {name: getattr(args, name) for name in fields if hasattr(args, name)}
    print(f"[수정 완료] {format_transaction(service.update(args.id, changes))}")


def run_delete(service: BudgetService, args: argparse.Namespace) -> None:
    print(f"[삭제 완료] {format_transaction(service.delete(args.id))}")


def run_import(service: BudgetService, args: argparse.Namespace) -> None:
    result = service.import_csv(args.source)
    print(f"[완료] imported={result.imported}, skipped={result.skipped}")
    for reason in result.reasons:
        print(f"  - {reason}")
    if result.skipped > len(result.reasons):
        print(f"  - 그 외 {result.skipped - len(result.reasons)}건")


def run_export(service: BudgetService, args: argparse.Namespace) -> None:
    if not (args.month or args.from_date or args.to_date):
        raise ValidationError(
            "내보낼 기간 조건이 없습니다.",
            "--month YYYY-MM 또는 --from YYYY-MM-DD --to YYYY-MM-DD 를 입력하세요.",
        )
    condition = TransactionFilter(
        month=args.month, from_date=args.from_date, to_date=args.to_date
    )
    count = service.export_csv(args.out, condition)
    print(f"[완료] {args.out} ({count} records)")


# ---------- 시작 ----------

@handle_errors
def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    data_dir: Path = getattr(args, "data_dir", Path("data"))
    data_dir.mkdir(parents=True, exist_ok=True)

    log_file = logging.FileHandler(data_dir / "app.log", encoding="utf-8")
    log_file.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    logger.addHandler(log_file)

    service = BudgetService(data_dir)
    if service.initialize():
        print(f"[안내] 저장 파일을 새로 만들었습니다: {data_dir}", file=sys.stderr)
    args.run(service, args)
    sys.stdout.flush()
    return 0
