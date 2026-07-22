"""스크래퍼/매칭/DB 단위 테스트 (네트워크 없이 동작)."""

import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from naver_rank_tracker.scraper import (  # noqa: E402
    NaverShoppingScraper, Product, _strip_tags, _to_int,
)
from naver_rank_tracker.database import Database  # noqa: E402
from naver_rank_tracker.tracker import RankTracker, TrackTarget  # noqa: E402


SAMPLE_API_RESPONSE = {
    "shoppingResult": {
        "products": [
            {"id": "1001", "productTitle": "<b>블루투스</b> 무선 이어폰",
             "mallName": "우리몰", "price": "39,000",
             "mallProductUrl": "http://x/1001", "category1Name": "디지털"},
            {"id": "1002", "productTitle": "일반 유선 이어폰",
             "mallName": "다른몰", "price": "9900",
             "mallProductUrl": "http://x/1002"},
            {"id": "9999", "productTitle": "광고 이어폰", "mallName": "광고몰",
             "adId": "AD1", "price": "1000"},
        ]
    }
}


class FakeScraper(NaverShoppingScraper):
    """네트워크 대신 고정 응답을 반환하는 스크래퍼."""

    def _fetch_page(self, keyword, page, sort):
        return SAMPLE_API_RESPONSE if page == 1 else {"shoppingResult": {"products": []}}


class TestHelpers(unittest.TestCase):
    def test_strip_tags(self):
        self.assertEqual(_strip_tags("<b>무선</b> 이어폰"), "무선 이어폰")

    def test_to_int(self):
        self.assertEqual(_to_int("39,000"), 39000)
        self.assertIsNone(_to_int("가격없음"))


class TestParsingAndRank(unittest.TestCase):
    def setUp(self):
        self.scraper = FakeScraper(delay=0)

    def test_ad_products_excluded_and_ranked(self):
        products = self.scraper.search("이어폰", max_rank=50)
        self.assertEqual(len(products), 2)  # 광고 제외
        self.assertEqual(products[0].rank, 1)
        self.assertEqual(products[0].title, "블루투스 무선 이어폰")
        self.assertEqual(products[1].rank, 2)

    def test_matching(self):
        target = TrackTarget(label="t", keyword="이어폰",
                             mall_name="우리몰", title_query="블루투스")
        products = self.scraper.search("이어폰")
        self.assertTrue(target.matches(products[0]))
        self.assertFalse(target.matches(products[1]))

    def test_target_requires_criteria(self):
        with self.assertRaises(ValueError):
            TrackTarget(label="t", keyword="이어폰")


class TestTrackerWithDB(unittest.TestCase):
    def test_check_and_store(self):
        with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as tf:
            db_path = tf.name
        try:
            db = Database(db_path)
            tracker = RankTracker(db, FakeScraper(delay=0))
            target = TrackTarget(label="이어폰-우리몰", keyword="이어폰",
                                 mall_name="우리몰")
            result = tracker.check_and_store(target)
            self.assertTrue(result.found)
            self.assertEqual(result.rank, 1)
            self.assertEqual(result.page, 1)

            latest = db.latest_ranks()
            self.assertEqual(len(latest), 1)
            self.assertEqual(latest[0]["rank"], 1)

            # 미노출 케이스
            missing = TrackTarget(label="없음", keyword="이어폰",
                                  mall_name="존재하지않는몰")
            miss_result = tracker.check_and_store(missing)
            self.assertFalse(miss_result.found)
            db.close()
        finally:
            os.unlink(db_path)


if __name__ == "__main__":
    unittest.main()
