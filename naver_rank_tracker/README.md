# 네이버 쇼핑 순위 추적기 (Naver Rank Tracker)

특정 키워드로 **네이버 쇼핑**을 검색하여 원하는 상품의 노출 순위를
추적하고, 그 이력을 SQLite 데이터베이스에 저장하는 Python 도구입니다.

- 키워드 검색 결과에서 광고 상품을 제외한 **실제 노출 순위** 계산
- **몰명 / 상품ID / 상품명 키워드** 조합으로 대상 상품 매칭
- 조회할 때마다 순위를 **이력으로 저장** → 순위 변화 추적
- 네트워크 없이 도는 단위 테스트 포함

> ⚠️ 이 도구는 네이버 쇼핑 검색 페이지가 내부적으로 사용하는 API를
> 호출합니다(공식 OpenAPI 아님). 과도한 요청은 봇으로 감지되어 차단될
> 수 있으니 `--delay` 값을 충분히 두고 사용하세요. 기본값은 **20초**이며,
> 그보다 작은 값은 허용되지 않습니다.

## 설치

```bash
cd naver_rank_tracker
python3 -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
```

## 사용법

### 1. 키워드로 바로 순위/결과 조회 (저장 안 함)

```bash
# 상위 결과 표로 출력
python -m naver_rank_tracker search "무선 이어폰" --limit 10

# 특정 몰 / 상품명으로 필터링
python -m naver_rank_tracker search "무선 이어폰" --mall "우리몰" --title "블루투스"
```

### 2. 여러 대상을 한 번에 추적하고 DB에 기록

`targets.json` 파일을 만듭니다 (`targets.example.json` 참고):

```json
{
  "targets": [
    {
      "label": "무선이어폰 - 우리몰",
      "keyword": "무선 이어폰",
      "mall_name": "우리몰",
      "title_query": "블루투스"
    },
    {
      "label": "캠핑의자 상품ID 매칭",
      "keyword": "캠핑 의자",
      "product_id": "82640000000"
    }
  ]
}
```

```bash
python -m naver_rank_tracker track --config targets.json --db naver_ranks.db
```

각 대상의 현재 순위가 출력되고, 결과가 `naver_ranks.db` 에 기록됩니다.

### 3. 엑셀 시트에 현재 순위 채워넣기

`MID`, `키워드`, 그리고 순위를 기록할 열이 있는 `.xlsx` 파일(예:
`네이버쇼핑_순위추적.xlsx`, 시트명 `순위추적`)을 읽어, 각 행의
**MID(상품ID) 정확 매칭**으로 현재 순위를 조회하고 지정한 순위 열에
채워 **원본 파일에 저장**합니다.

```bash
# 순위 열 헤더가 "현재 2026-07-22" 처럼 시작하는 경우 접두어 "현재" 로 지정
python -m naver_rank_tracker excel "네이버쇼핑_순위추적.xlsx" \
    --sheet 순위추적 --rank-col 현재
```

- **헤더 행은 자동 감지**됩니다(제목/그룹헤더가 위에 있어도 MID·키워드 열이
  있는 행을 스스로 찾음). 필요하면 `--header-row 4` 처럼 직접 지정할 수 있습니다.
- 순위 열 이름은 **접두어 매칭**을 지원합니다. `--rank-col 현재` 는 헤더가
  `현재\n2026-07-22` 처럼 줄바꿈·날짜를 포함해도 매칭됩니다.
- 검색 결과 안에서 MID가 일치하는 상품의 순위를 기록합니다.
- 지정 범위(`--max-rank`, 기본 200위) 안에 없으면 `미노출` 로 기록합니다.
- MID나 키워드가 비어 있는 행은 건너뛰며, **기존 수식(변동 계산 등)은 보존**됩니다.

옵션:

| 옵션 | 설명 | 기본값 |
|------|------|--------|
| `--sheet` | 대상 시트 이름 | `순위추적` |
| `--mid-col` | MID 열 이름 | `MID` |
| `--keyword-col` | 키워드 열 이름 | `키워드` |
| `--rank-col` | 순위를 기록할 열 이름 (접두어 매칭) | `순위` |
| `--checked-col` | 조회시각을 기록할 열 이름(선택) | 없음 |
| `--header-row` | 헤더가 있는 행 번호 | 자동 감지 |
| `--db` | 지정 시 순위 이력을 SQLite에도 저장 | 없음 |
| `--limit` | 처리할 최대 행 수 (예: `1` 이면 최상단 1개만 테스트) | 전체 |

```bash
# 최상단 1개 키워드만 조회해서 동작 테스트
python -m naver_rank_tracker --delay 25 excel "네이버쇼핑_순위추적.xlsx" \
    --rank-col 현재 --limit 1
```

```bash
# 조회시각도 함께 기록하고, 이력을 DB에도 남기기
python -m naver_rank_tracker --delay 25 excel "네이버쇼핑_순위추적.xlsx" \
    --sheet 순위추적 --checked-col 조회일시 --db naver_ranks.db
```

> 💡 이 명령은 **네이버 접속이 가능한 로컬 PC**에서 실행해야 합니다.

### 4. 저장된 순위 이력 조회

```bash
# 전체 대상의 최근 순위 요약
python -m naver_rank_tracker history --db naver_ranks.db

# 특정 대상(ID)의 순위 변화 이력
python -m naver_rank_tracker history --db naver_ranks.db --target 1
```

### 정기 추적 (cron 예시)

```bash
# 매일 오전 9시에 순위 조회 후 기록
0 9 * * * cd /path/to/naver_rank_tracker && .venv/bin/python -m naver_rank_tracker track --config targets.json --db naver_ranks.db >> track.log 2>&1
```

## 매칭 규칙

`mall_name`, `product_id`, `title_query` 중 **지정한 조건을 모두** 만족하는
검색 결과의 **첫 번째** 상품을 대상으로 봅니다 (최소 1개 조건 필수).

| 필드 | 설명 | 매칭 방식 |
|------|------|-----------|
| `mall_name` | 판매처(몰) 이름 | 부분 일치(대소문자 무시) |
| `product_id` | 네이버 상품 ID(nvMid) | 완전 일치 |
| `title_query` | 상품명 키워드 | 모든 단어 포함(부분 일치) |

## 프로젝트 구조

```
naver_rank_tracker/
├── naver_rank_tracker/
│   ├── scraper.py     # 네이버 쇼핑 검색 결과 수집
│   ├── database.py    # SQLite 저장 계층
│   ├── tracker.py     # 매칭 + 순위 산출 + 저장 오케스트레이션
│   ├── cli.py         # 커맨드라인 인터페이스
│   └── __main__.py    # python -m 실행 진입점
├── tests/             # 단위 테스트 (네트워크 불필요)
├── targets.example.json
├── requirements.txt
└── README.md
```

## 테스트

```bash
python -m unittest discover -s tests -v
```

## 참고

- 검색 API가 403/차단 페이지를 반환하면 `[오류] ...` 메시지가 출력됩니다.
  IP 차단, 요청 빈도 과다, 헤더 변경 등이 원인일 수 있습니다.
- 순위는 광고 상품을 제외한 자연 검색 결과 기준입니다.
