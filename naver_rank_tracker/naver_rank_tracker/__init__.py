"""네이버 쇼핑 순위 추적기 (Naver Shopping Rank Tracker).

특정 키워드로 네이버 쇼핑을 검색하여 원하는 상품의 노출 순위를
추적하고 SQLite 데이터베이스에 이력으로 저장한다.
"""

__version__ = "0.1.0"

from .scraper import NaverShoppingScraper, Product
from .database import Database
from .tracker import RankTracker, TrackTarget, RankResult

__all__ = [
    "NaverShoppingScraper",
    "Product",
    "Database",
    "RankTracker",
    "TrackTarget",
    "RankResult",
]
