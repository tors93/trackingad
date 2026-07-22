"""엑셀 순위추적 시트 연동 테스트 (네트워크 없이 동작)."""

import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from openpyxl import Workbook, load_workbook  # noqa: E402

from naver_rank_tracker.database import Database  # noqa: E402
from naver_rank_tracker.excel import ExcelColumns, update_workbook  # noqa: E402
from naver_rank_tracker.tracker import RankTracker  # noqa: E402
from naver_rank_tracker.scraper import NaverShoppingScraper  # noqa: E402


# rank 1..3 에 서로 다른 MID를 가진 상품을 반환하는 가짜 응답.
def _fake_response():
    products = [
        {"id": "1001", "productTitle": "상품 A", "mallName": "몰A",
         "price": "10000", "mallProductUrl": "http://x/1001"},
        {"id": "1002", "productTitle": "상품 B", "mallName": "몰B",
         "price": "20000", "mallProductUrl": "http://x/1002"},
        {"id": "1003", "productTitle": "상품 C", "mallName": "몰C",
         "price": "30000", "mallProductUrl": "http://x/1003"},
    ]
    return {"shoppingResult": {"products": products}}


class FakeScraper(NaverShoppingScraper):
    def _fetch_page(self, keyword, page, sort):
        return _fake_response() if page == 1 else {"shoppingResult": {"products": []}}


def _make_sheet(path):
    wb = Workbook()
    ws = wb.active
    ws.title = "순위추적"
    ws.append(["MID", "키워드", "순위"])
    ws.append([1002, "테스트키워드", None])   # rank 2 로 채워져야 함 (숫자 MID)
    ws.append(["9999", "없는상품", None])       # 미노출
    ws.append([None, None, None])              # 빈 행 → 건너뜀
    ws.append(["1001", "", None])              # 키워드 없음 → 건너뜀
    wb.save(path)


class TestExcelUpdate(unittest.TestCase):
    def setUp(self):
        fd, self.path = tempfile.mkstemp(suffix=".xlsx")
        os.close(fd)
        _make_sheet(self.path)

    def tearDown(self):
        os.unlink(self.path)

    def test_fills_ranks(self):
        db = Database(":memory:")
        tracker = RankTracker(db, FakeScraper(delay=0))
        results = update_workbook(
            self.path, tracker, sheet="순위추적",
            columns=ExcelColumns(), max_rank=50,
        )
        db.close()

        by_row = {r.row: r for r in results}
        self.assertEqual(by_row[2].status, "ok")
        self.assertEqual(by_row[2].rank, 2)          # MID 1002 → 2위
        self.assertEqual(by_row[3].status, "not_found")
        self.assertEqual(by_row[5].status, "skipped")  # 키워드 없음
        # 완전 빈 행(4)은 결과에 포함되지 않음
        self.assertNotIn(4, by_row)

        wb = load_workbook(self.path)
        ws = wb["순위추적"]
        self.assertEqual(ws.cell(row=2, column=3).value, 2)
        self.assertEqual(ws.cell(row=3, column=3).value, "미노출")

    def test_auto_header_and_prefix_rank_column(self):
        # 실제 업로드 파일과 유사한 레이아웃:
        # 1행 제목, 3행 그룹헤더, 4행 실제 헤더, 순위열 헤더에 줄바꿈+날짜
        wb = Workbook()
        ws = wb.active
        ws.title = "순위추적"
        ws.append(["네이버 쇼핑 순위추적"])           # 1행 제목
        ws.append([])                                  # 2행 공백
        ws.append(["상품 정보", None, None, "순위 스냅샷"])  # 3행 그룹헤더
        ws.append(["상품명", "MID", "키워드", "현재\n2026-07-22"])  # 4행 헤더
        ws.append(["상품 A", 1002, "테스트키워드", None])  # 5행 → rank 2
        wb.save(self.path)

        db = Database(":memory:")
        tracker = RankTracker(db, FakeScraper(delay=0))
        # header_row 미지정(자동 감지), rank 열은 접두어 "현재" 로 지정
        results = update_workbook(
            self.path, tracker, sheet="순위추적",
            columns=ExcelColumns(rank="현재"),
        )
        db.close()

        self.assertEqual(len(results), 1)
        self.assertEqual(results[0].status, "ok")
        self.assertEqual(results[0].rank, 2)
        ws2 = load_workbook(self.path)["순위추적"]
        self.assertEqual(ws2.cell(row=5, column=4).value, 2)  # D열=현재

    def test_limit_processes_only_first(self):
        db = Database(":memory:")
        tracker = RankTracker(db, FakeScraper(delay=0))
        results = update_workbook(
            self.path, tracker, sheet="순위추적",
            columns=ExcelColumns(), max_rank=50, limit=1,
        )
        db.close()
        # 첫 유효 행(행2)만 처리되어야 한다.
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0].row, 2)
        self.assertEqual(results[0].rank, 2)
        # 나머지 행은 건드리지 않음 (행3 순위 열은 비어 있음)
        ws = load_workbook(self.path)["순위추적"]
        self.assertIsNone(ws.cell(row=3, column=3).value)

    def test_missing_column_raises(self):
        # 순위 열이 없는 시트
        wb = Workbook()
        ws = wb.active
        ws.title = "순위추적"
        ws.append(["MID", "키워드"])
        ws.append(["1001", "kw"])
        wb.save(self.path)

        db = Database(":memory:")
        tracker = RankTracker(db, FakeScraper(delay=0))
        with self.assertRaises(KeyError):
            update_workbook(self.path, tracker, sheet="순위추적")
        db.close()


if __name__ == "__main__":
    unittest.main()
