"""추적 대상을 검색 결과와 매칭하여 순위를 산출하는 핵심 로직."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from .database import Database
from .scraper import NaverShoppingScraper, Product


@dataclass
class TrackTarget:
    """순위를 추적할 대상 정의.

    ``mall_name``, ``product_id``, ``title_query`` 중 지정된 조건을
    모두 만족하는 첫 번째 상품을 대상으로 간주한다.
    최소 하나 이상의 매칭 조건이 있어야 한다.
    """

    label: str
    keyword: str
    mall_name: Optional[str] = None
    product_id: Optional[str] = None
    title_query: Optional[str] = None

    def __post_init__(self) -> None:
        if not (self.mall_name or self.product_id or self.title_query):
            raise ValueError(
                "mall_name, product_id, title_query 중 최소 하나는 지정해야 합니다."
            )

    def matches(self, product: Product) -> bool:
        if self.product_id and product.product_id != str(self.product_id):
            return False
        if self.mall_name and self.mall_name.lower() not in product.mall_name.lower():
            return False
        if self.title_query:
            needles = [w for w in self.title_query.lower().split() if w]
            title = product.title.lower()
            if not all(w in title for w in needles):
                return False
        return True


@dataclass
class RankResult:
    """순위 조회 1회 결과."""

    target: TrackTarget
    rank: Optional[int]
    page: Optional[int]
    product: Optional[Product]

    @property
    def found(self) -> bool:
        return self.rank is not None


class RankTracker:
    """스크래퍼와 데이터베이스를 묶어 순위를 조회/저장한다."""

    def __init__(
        self,
        db: Database,
        scraper: Optional[NaverShoppingScraper] = None,
    ) -> None:
        self.db = db
        self.scraper = scraper or NaverShoppingScraper()

    def find_rank(self, target: TrackTarget, *, max_rank: int = 200) -> RankResult:
        """검색 결과에서 대상의 순위를 찾는다. 미노출이면 rank=None."""
        page_size = self.scraper.page_size
        for product in self.scraper.iter_products(
            target.keyword, max_rank=max_rank
        ):
            if target.matches(product):
                page = (product.rank - 1) // page_size + 1
                return RankResult(
                    target=target, rank=product.rank,
                    page=page, product=product,
                )
        return RankResult(target=target, rank=None, page=None, product=None)

    def check_and_store(
        self, target: TrackTarget, *, max_rank: int = 200
    ) -> RankResult:
        """순위를 조회하고 결과를 DB에 기록한다."""
        target_id = self.db.add_target(
            label=target.label,
            keyword=target.keyword,
            mall_name=target.mall_name,
            product_id=target.product_id,
            title_query=target.title_query,
        )
        result = self.find_rank(target, max_rank=max_rank)
        self.db.record_rank(
            target_id,
            rank=result.rank,
            page=result.page,
            matched_id=result.product.product_id if result.product else None,
            matched_title=result.product.title if result.product else None,
            price=result.product.price if result.product else None,
        )
        return result
