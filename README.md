# 콘솔 가계부 (budget_app)

수입과 지출을 파일에 저장하고 검색, 요약, 예산 관리까지 하는 콘솔 프로그램입니다.

- Python 3.10 이상
- 표준 라이브러리만 사용 (`pip install` 불필요)

## 실행 방법

`budget_app` 폴더가 보이는 위치(이 README가 있는 폴더)에서 실행합니다.

```bash
python -m budget_app <명령> [옵션]
python -m budget_app --help
python -m budget_app search --help
```

## 저장 파일

기본 위치는 `./data`이며 `--data-dir 폴더`로 바꿀 수 있습니다.
형식은 한 줄에 JSON 하나를 적는 **JSONL**(UTF-8)입니다.

| 파일 | 내용 | 한 줄 예시 |
| --- | --- | --- |
| `transactions.jsonl` | 거래 | `{"id": "TX-000001", "type": "expense", "date": "2024-01-15", "amount": 15000, "category": "food", "memo": "점심", "tags": ["meal"]}` |
| `categories.jsonl` | 카테고리 | `{"name": "food"}` |
| `budgets.jsonl` | 월 예산 | `{"month": "2024-01", "amount": 500000}` |
| `app.log` | 실행 로그와 소요 시간 | |

- 파일이 없으면 처음 실행할 때 자동으로 만듭니다.
- 카테고리 파일이 비어 있으면 기본 카테고리(`food`, `transport`, `rent`, `salary`, `etc`)를 자동으로 만듭니다.

## 주요 명령

```bash
# 거래 추가 (대화형)
python -m budget_app add

# 목록: 최신순, 기본 10건
python -m budget_app list --limit 3

# 검색: 조건을 여러 개 쓰면 모두 만족하는 거래만, 기본 50건
python -m budget_app search --from 2024-01-01 --to 2024-01-31 --category food
python -m budget_app search --type expense --q 점심 --tag meal

# 수정 (옵션 방식), 삭제
python -m budget_app update --id TX-000001 --amount 20000 --memo "저녁"
python -m budget_app delete --id TX-000001

# 예산, 월별 요약
python -m budget_app budget set --month 2024-01 --amount 500000
python -m budget_app budget list
python -m budget_app summary --month 2024-01 --top 3

# 카테고리 (add, remove는 대화형)
python -m budget_app category add
python -m budget_app category list
python -m budget_app category remove

# CSV
python -m budget_app export --out export.csv --month 2024-01
python -m budget_app export --out export.csv --from 2024-01-01 --to 2024-03-31
python -m budget_app import --from import.csv
```

## 동작 규칙

- **update는 옵션 방식으로 고정**합니다. 적은 항목만 바뀌고, `--memo ""`처럼 빈 값을 주면 비워집니다.
- **미래 날짜**는 예정된 거래를 적을 수 있게 허용합니다. `add`에서는 오타를 막기 위해 한 번 확인하고, `update`와 `import`는 확인 없이 반영합니다.
- **최신순**은 날짜 기준이며, 같은 날짜면 id가 큰 거래가 먼저입니다.
- **사용 중인 카테고리는 삭제할 수 없습니다.** 해당 거래의 카테고리를 먼저 바꿔야 합니다.
- **id**는 현재 가장 큰 번호 + 1입니다. 가장 마지막 번호의 거래를 삭제하면 그 번호는 다시 쓰입니다.
- 한 저장 폴더에 여러 프로그램이 동시에 쓰는 상황은 지원하지 않습니다.

## import/export CSV 스키마

UTF-8, 첫 줄은 헤더입니다.

| column | required | 설명 |
| --- | --- | --- |
| date | Y | YYYY-MM-DD |
| type | Y | income / expense |
| category | Y | 등록된 카테고리 |
| amount | Y | 양수 정수 |
| memo | N | 문자열 |
| tags | N | 쉼표(,) 구분 문자열 |

```csv
date,type,category,amount,memo,tags
2024-01-15,expense,food,15000,점심,"meal,회사"
2024-01-14,income,salary,3000000,,
```

- import는 잘못된 줄을 건너뛰고 이유를 출력합니다. 파일 자체를 읽을 수 없으면 한 건도 반영하지 않습니다.
- id는 CSV에 없으므로, 같은 파일을 두 번 import하면 거래가 중복 등록됩니다.
- export는 `--month` 또는 `--from`/`--to` 조건이 필요하며, 저장된 순서대로 내보냅니다.

## 구조

| 모듈 | 책임 |
| --- | --- |
| `cli.py` | 명령어 해석, 입력, 출력 |
| `service.py` | 규칙과 계산 (검색, 요약, 예산, CSV) |
| `repository.py` | JSONL 파일 읽기/쓰기 |
| `models.py` | 데이터 구조와 값 검증 |
| `decorators.py` | 예외 처리, 실행 로그, 시간 측정 |
| `errors.py` | 원인 + 힌트를 가진 예외 |

- **스트리밍:** `yield`로 한 줄씩 읽고, `heapq.nlargest`로 출력할 건수만 메모리에 둡니다.
- **안전한 저장:** 수정과 삭제는 임시 파일에 모두 쓴 뒤 `os.replace`로 교체합니다. 중간에 실패해도 원본이 남습니다.
- **손상된 줄:** 경고 후 건너뛰며, 수정이나 삭제를 해도 원본 줄은 보존합니다.

## 종료 코드

| 코드 | 의미 |
| --- | --- |
| 0 | 정상 |
| 1 | 실행 중 오류 (없는 id, 잘못된 값, 파일 문제 등) |
| 2 | 명령어나 옵션을 잘못 입력 |
| 130 | Ctrl+C로 취소 |
