"""네이버 쇼핑 검색 결과를 수집하는 스크래퍼.

네이버 쇼핑 검색 페이지가 내부적으로 사용하는 검색 API
(``search.shopping.naver.com/api/search/all``)를 호출하여
상품 목록을 페이지 단위로 가져온다.

주의: 이 엔드포인트는 공식 OpenAPI가 아니라 웹 검색 페이지가
사용하는 내부 API이다. 과도한 요청은 차단(봇 감지)될 수 있으므로
요청 간 지연(delay)을 두고 사용하는 것을 권장한다.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Iterator, Optional

import requests

SEARCH_API = "https://search.shopping.naver.com/api/search/all"

DEFAULT_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
    ),
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "ko-KR,ko;q=0.9,en-US;q=0.8,en;q=0.7",
    "Referer": "https://search.shopping.naver.com/search/all",
    "Connection": "keep-alive",
}


class ScrapeError(RuntimeError):
    """검색 결과 수집에 실패했을 때 발생한다."""


@dataclass
class Product:
    """검색 결과 상품 한 건.

    Attributes:
        rank: 검색 결과 전체 기준 노출 순위 (1부터 시작).
        product_id: 네이버 상품 식별자(nvMid).
        title: 상품명 (HTML 태그가 제거된 형태).
        mall_name: 판매처(몰) 이름.
        price: 최저가(정수, 원). 파싱 실패 시 None.
        url: 상품 상세 페이지 URL.
        category: 카테고리 경로(1~4 depth를 " > "로 연결).
    """

    rank: int
    product_id: str
    title: str
    mall_name: str
    price: Optional[int]
    url: str
    category: str = ""


def _strip_tags(text: str) -> str:
    """네이버가 검색어 강조용으로 넣는 <b> 등의 태그를 제거한다."""
    if not text:
        return ""
    out = []
    in_tag = False
    for ch in text:
        if ch == "<":
            in_tag = True
        elif ch == ">":
            in_tag = False
        elif not in_tag:
            out.append(ch)
    return "".join(out).strip()


def _to_int(value: object) -> Optional[int]:
    try:
        return int(str(value).replace(",", "").strip())
    except (ValueError, TypeError):
        return None


class NaverShoppingScraper:
    """네이버 쇼핑 검색 결과를 페이지 단위로 수집한다."""

    def __init__(
        self,
        *,
        page_size: int = 40,
        delay: float = 20.0,
        timeout: float = 10.0,
        max_retries: int = 3,
        session: Optional[requests.Session] = None,
    ) -> None:
        """스크래퍼를 초기화한다.

        Args:
            page_size: 한 번에 가져올 상품 수 (네이버 최대 80).
            delay: 페이지 요청 사이의 지연(초). 봇 차단 완화용. 기본 20초.
            timeout: 개별 HTTP 요청 타임아웃(초).
            max_retries: 요청 실패 시 재시도 횟수.
            session: 재사용할 requests 세션(선택).
        """
        self.page_size = page_size
        self.delay = delay
        self.timeout = timeout
        self.max_retries = max_retries
        self.session = session or requests.Session()
        self.session.headers.update(DEFAULT_HEADERS)

    def _fetch_page(self, keyword: str, page: int, sort: str) -> dict:
        params = {
            "sort": sort,
            "pagingIndex": page,
            "pagingSize": self.page_size,
            "viewType": "list",
            "productSet": "total",
            "query": keyword,
            "iq": "",
            "eq": "",
            "xq": "",
        }
        last_err: Optional[Exception] = None
        for attempt in range(1, self.max_retries + 1):
            try:
                resp = self.session.get(
                    SEARCH_API, params=params, timeout=self.timeout
                )
                if resp.status_code != 200:
                    raise ScrapeError(
                        f"검색 API가 상태코드 {resp.status_code} 를 반환했습니다 "
                        f"(봇 차단 가능성). keyword={keyword!r} page={page}"
                    )
                try:
                    return resp.json()
                except ValueError as exc:
                    raise ScrapeError(
                        "검색 API 응답을 JSON으로 파싱하지 못했습니다 "
                        "(차단 페이지가 반환되었을 수 있습니다)."
                    ) from exc
            except (requests.RequestException, ScrapeError) as exc:
                last_err = exc
                if attempt < self.max_retries:
                    time.sleep(self.delay * attempt)
        raise ScrapeError(f"검색 요청에 실패했습니다: {last_err}") from last_err

    @staticmethod
    def _parse_products(data: dict, start_rank: int) -> list[Product]:
        result = data.get("shoppingResult") or {}
        raw_products = result.get("products") or []
        products: list[Product] = []
        rank = start_rank
        for item in raw_products:
            # 광고 상품은 순위 집계에서 제외한다.
            if item.get("adId") or item.get("adcrUrl"):
                continue
            category = " > ".join(
                str(item.get(key, "")).strip()
                for key in ("category1Name", "category2Name",
                            "category3Name", "category4Name")
                if item.get(key)
            )
            products.append(
                Product(
                    rank=rank,
                    product_id=str(item.get("id") or item.get("nvMid") or ""),
                    title=_strip_tags(item.get("productTitle", "")),
                    mall_name=str(item.get("mallName", "")).strip(),
                    price=_to_int(item.get("price")),
                    url=str(item.get("mallProductUrl")
                            or item.get("crUrl") or ""),
                    category=category,
                )
            )
            rank += 1
        return products

    def iter_products(
        self,
        keyword: str,
        *,
        max_rank: int = 200,
        sort: str = "rel",
    ) -> Iterator[Product]:
        """키워드 검색 결과 상품을 순위 순서대로 순회한다.

        Args:
            keyword: 검색어.
            max_rank: 최대 몇 위까지 수집할지.
            sort: 정렬 기준. "rel"(관련도), "price_asc", "date" 등.

        Yields:
            Product: 순위가 매겨진 상품.
        """
        collected = 0
        page = 1
        while collected < max_rank:
            data = self._fetch_page(keyword, page, sort)
            products = self._parse_products(data, start_rank=collected + 1)
            if not products:
                break
            for product in products:
                if collected >= max_rank:
                    return
                yield product
                collected += 1
            page += 1
            if self.delay:
                time.sleep(self.delay)

    def search(
        self,
        keyword: str,
        *,
        max_rank: int = 200,
        sort: str = "rel",
    ) -> list[Product]:
        """키워드 검색 결과를 리스트로 반환한다."""
        return list(self.iter_products(keyword, max_rank=max_rank, sort=sort))
