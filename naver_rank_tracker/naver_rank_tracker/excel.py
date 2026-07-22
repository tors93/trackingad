"""엑셀(.xlsx) 순위추적 시트 연동.

'순위추적' 시트를 읽어 각 행의 **MID(상품ID)** 와 **키워드** 로
네이버 쇼핑에서 현재 순위를 조회한 뒤, '순위' 열에 값을 채워 저장한다.

기본 열 이름:
    - MID   : 네이버 상품 ID (product_id / nvMid)
    - 키워드 : 검색어
    - 순위   : 조회 결과가 기록될 열 (비어 있어도 됨)

매칭은 MID 정확 일치를 기준으로 한다.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Callable, Optional

from openpyxl import load_workbook

from .scraper import ScrapeError
from .tracker import RankTracker, TrackTarget

# 미노출(검색 결과 max_rank 안에 없음)일 때 순위 열에 기록할 값.
NOT_FOUND_LABEL = "미노출"


@dataclass
class ExcelColumns:
    """시트에서 사용할 열 이름."""

    mid: str = "MID"
    keyword: str = "키워드"
    rank: str = "순위"
    checked_at: Optional[str] = None  # 지정 시 조회시각을 이 열에 기록


@dataclass
class RowResult:
    """한 행 처리 결과."""

    row: int
    mid: str
    keyword: str
    rank: Optional[int]
    status: str  # "ok" | "not_found" | "skipped" | "error"
    message: str = ""


def _norm(text: object) -> str:
    """헤더 비교용 정규화: 줄바꿈/연속 공백을 단일 공백으로."""
    return " ".join(str(text).split()) if text is not None else ""


def _header_map(ws, header_row: int) -> dict[str, int]:
    """헤더 행에서 {정규화된 열이름: 열번호(1-based)} 매핑을 만든다."""
    mapping: dict[str, int] = {}
    for col in range(1, ws.max_column + 1):
        value = ws.cell(row=header_row, column=col).value
        if value is not None and _norm(value):
            mapping[_norm(value)] = col
    return mapping


def _resolve_column(header: dict[str, int], name: str) -> Optional[int]:
    """열 이름을 열번호로 해석한다.

    1) 정규화 후 완전 일치, 2) 실패 시 접두어 일치 순으로 찾는다.
    (예: "현재" -> 헤더 "현재 2026-07-22" 에 매칭)
    """
    key = _norm(name)
    if key in header:
        return header[key]
    matches = [col for hdr, col in header.items() if hdr.startswith(key)]
    return matches[0] if len(matches) == 1 else None


def _clean(value: object) -> str:
    if value is None:
        return ""
    text = str(value).strip()
    # 엑셀이 숫자 MID를 float으로 읽어 "12345.0" 이 되는 경우 방지.
    if text.endswith(".0") and text[:-2].isdigit():
        text = text[:-2]
    return text


def _detect_header_row(ws, cols: "ExcelColumns", scan_rows: int = 15) -> int:
    """MID/키워드 열 이름이 모두 보이는 첫 행을 헤더 행으로 추정한다."""
    for row in range(1, min(scan_rows, ws.max_row) + 1):
        header = _header_map(ws, row)
        if (_resolve_column(header, cols.mid) is not None
                and _resolve_column(header, cols.keyword) is not None):
            return row
    return 1


def update_workbook(
    path: str,
    tracker: RankTracker,
    *,
    sheet: Optional[str] = None,
    columns: Optional[ExcelColumns] = None,
    header_row: Optional[int] = None,
    max_rank: int = 200,
    db_target_store: bool = False,
    limit: Optional[int] = None,
    progress: Optional[Callable[[RowResult], None]] = None,
) -> list[RowResult]:
    """워크북을 읽어 순위를 채우고 저장한다.

    Args:
        path: .xlsx 파일 경로.
        tracker: 순위 조회에 사용할 RankTracker.
        sheet: 대상 시트 이름. None이면 첫 번째 시트.
        columns: 열 이름 설정. None이면 기본값(MID/키워드/순위).
        header_row: 헤더가 위치한 행 번호(1-based). None이면 자동 감지.
        max_rank: 최대 조회 순위.
        db_target_store: True면 조회 결과를 tracker.db에도 이력 저장.
        limit: 처리할 최대 데이터 행 수(선택). 예: 1이면 첫 대상만 처리.
        progress: 각 행 처리 후 호출되는 콜백(선택).

    Returns:
        각 데이터 행의 처리 결과 리스트.
    """
    cols = columns or ExcelColumns()
    wb = load_workbook(path)
    ws = wb[sheet] if sheet else wb.active

    if header_row is None:
        header_row = _detect_header_row(ws, cols)

    header = _header_map(ws, header_row)
    mid_c = _resolve_column(header, cols.mid)
    kw_c = _resolve_column(header, cols.keyword)
    rank_c = _resolve_column(header, cols.rank)

    missing = [
        name for name, col in (
            (cols.mid, mid_c), (cols.keyword, kw_c), (cols.rank, rank_c)
        ) if col is None
    ]
    if missing:
        raise KeyError(
            f"시트 '{ws.title}' 의 {header_row}행에서 다음 열을 찾지 못했습니다: "
            f"{missing}. 실제 헤더: {list(header)}"
        )

    checked_c = (
        _resolve_column(header, cols.checked_at) if cols.checked_at else None
    )

    results: list[RowResult] = []
    processed = 0  # 실제 순위 조회를 시도한 행 수 (limit 기준)
    now = datetime.now().strftime("%Y-%m-%d %H:%M")

    for row in range(header_row + 1, ws.max_row + 1):
        mid = _clean(ws.cell(row=row, column=mid_c).value)
        keyword = _clean(ws.cell(row=row, column=kw_c).value)

        # MID, 키워드가 모두 없는 빈 행은 건너뛴다.
        if not mid and not keyword:
            continue
        if not mid or not keyword:
            res = RowResult(row, mid, keyword, None, "skipped",
                            "MID 또는 키워드가 비어 있음")
            results.append(res)
            if progress:
                progress(res)
            continue

        target = TrackTarget(label=keyword, keyword=keyword, product_id=mid)
        try:
            if db_target_store:
                rr = tracker.check_and_store(target, max_rank=max_rank)
            else:
                rr = tracker.find_rank(target, max_rank=max_rank)
        except ScrapeError as exc:
            ws.cell(row=row, column=rank_c).value = "조회실패"
            res = RowResult(row, mid, keyword, None, "error", str(exc))
            results.append(res)
            if progress:
                progress(res)
            processed += 1
            if limit and processed >= limit:
                break
            continue

        if rr.found:
            ws.cell(row=row, column=rank_c).value = rr.rank
            status = "ok"
        else:
            ws.cell(row=row, column=rank_c).value = NOT_FOUND_LABEL
            status = "not_found"

        if checked_c:
            ws.cell(row=row, column=checked_c).value = now

        res = RowResult(row, mid, keyword, rr.rank, status)
        results.append(res)
        if progress:
            progress(res)
        processed += 1
        if limit and processed >= limit:
            break

    wb.save(path)
    return results
