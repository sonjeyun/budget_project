"""여러 함수에 공통으로 필요한 기능(예외 처리, 로그, 시간 측정)."""

from __future__ import annotations

import functools
import logging
import os
import sys
import time
from collections.abc import Callable
from typing import ParamSpec, TypeVar

from .errors import AppError

P = ParamSpec("P")
R = TypeVar("R")

logger = logging.getLogger("budget_app")
logger.setLevel(logging.INFO)
logger.propagate = False
logger.addHandler(logging.NullHandler())


def print_error(message: str, hint: str = "") -> None:
    print(f"[오류] {message}", file=sys.stderr)
    if hint:
        print(f"[힌트] {hint}", file=sys.stderr)


def handle_errors(func: Callable[P, int]) -> Callable[P, int]:
    """예외를 '원인 + 힌트' 메시지와 종료 코드로 바꾼다."""

    @functools.wraps(func)
    def wrapper(*args: P.args, **kwargs: P.kwargs) -> int:
        try:
            return func(*args, **kwargs)
        except AppError as error:
            print_error(error.message, error.hint)
            return 1
        except EOFError:
            print()
            print_error("입력이 끝나 작업을 취소했습니다.", "명령을 다시 실행하세요.")
            return 1
        except KeyboardInterrupt:
            print()
            print_error("사용자가 작업을 취소했습니다.", "명령을 다시 실행하세요.")
            return 130
        except BrokenPipeError:
            # `list | head`처럼 받는 쪽이 먼저 닫힌 경우. 종료 시 재출력 오류를 막는다.
            os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
            return 1
        except OSError as error:
            print_error(
                f"파일을 처리하지 못했습니다: {error.filename or ''} "
                f"({error.strerror or error})",
                "경로, 파일 권한, 디스크 용량을 확인하세요.",
            )
            return 1
        except Exception:
            # 화면에는 스택트레이스를 숨기고, 원인 추적용으로 로그 파일에만 남긴다.
            logger.exception("예상하지 못한 오류")
            print_error(
                "예상하지 못한 문제가 발생했습니다.",
                "저장 폴더의 app.log 파일을 확인하세요.",
            )
            return 1

    return wrapper


def log_execution(func: Callable[P, R]) -> Callable[P, R]:
    """실행 결과와 걸린 시간을 로그 파일(app.log)에 남긴다."""

    @functools.wraps(func)
    def wrapper(*args: P.args, **kwargs: P.kwargs) -> R:
        started = time.perf_counter()
        status = "실패"
        try:
            result = func(*args, **kwargs)
            status = "성공"
            return result
        finally:
            elapsed = (time.perf_counter() - started) * 1000
            logger.info("%s %s (%.1fms)", func.__name__, status, elapsed)

    return wrapper
