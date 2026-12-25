"""`python -m budget_app` 으로 실행했을 때의 시작점."""

import sys

from .cli import main

if __name__ == "__main__":
    # main()이 돌려준 숫자가 프로그램의 종료 코드가 된다. (0 = 정상)
    sys.exit(main())
