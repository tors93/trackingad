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
from urllib.parse import quote

import requests

SEARCH_API = "https://search.shopping.naver.com/api/search/all"
SEARCH_PAGE = "https://search.shopping.naver.com/search/all"

# 실제 크롬 브라우저(Windows)와 동일한 User-Agent / Client Hints.
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36"
)
SEC_CH_UA = '"Chromium";v="122", "Not(A:Brand";v="24", "Google Chrome";v="122"'

# XHR(API) 호출용 헤더 — 실제 페이지의 fetch 요청을 모방한다.
API_HEADERS = {
    "User-Agent": USER_AGENT,
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "ko-KR,ko;q=0.9,en-US;q=0.8,en;q=0.7",
    "sec-ch-ua": SEC_CH_UA,
    "sec-ch-ua-mobile": "?0",
    "sec-ch-ua-platform": '"Windows"',
    "sec-fetch-dest": "empty",
    "sec-fetch-mode": "cors",
    "sec-fetch-site": "same-origin",
    "Connection": "keep-alive",
}

# HTML 페이지 방문용 헤더 — 쿠키를 얻기 위한 최초 네비게이션.
PAGE_HEADERS = {
    "User-Agent": USER_AGENT,
    "Accept": (
        "text/html,application/xhtml+xml,application/xml;q=0.9,"
        "image/avif,image/webp,image/apng,*/*;q=0.8"
    ),
    "Accept-Language": "ko-KR,ko;q=0.9,en-US;q=0.8,en;q=0.7",
    "sec-ch-ua": SEC_CH_UA,
    "sec-ch-ua-mobile": "?0",
    "sec-ch-ua-platform": '"Windows"',
    "sec-fetch-dest": "document",
    "sec-fetch-mode": "navigate",
    "sec-fetch-site": "none",
    "sec-fetch-user": "?1",
    "upgrade-insecure-requests": "1",
}

# 봇 차단 등으로 재시도할 가치가 있는 상태코드.
RETRYABLE_STATUS = {403, 418, 429, 500, 502, 503}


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
        self.session.headers.update(API_HEADERS)
        self._primed_for: Optional[str] = None

    def _referer_for(self, keyword: str) -> str:
        return f"{SEARCH_PAGE}?query={quote(keyword)}"

    def _prime(self, keyword: str) -> None:
        """검색 HTML 페이지를 먼저 방문해 세션 쿠키를 확보한다.

        네이버는 쿠키/Referer 없이 API를 직접 호출하면 봇으로 감지하여
        418 등을 반환하는 경우가 많다. 실제 사용자가 검색 페이지를 연 뒤
        결과를 불러오는 흐름을 모방한다. 키워드마다 1회만 수행한다.
        """
        if self._primed_for == keyword:
            return
        try:
            self.session.get(
                SEARCH_PAGE,
                params={"query": keyword},
                headers=PAGE_HEADERS,
                timeout=self.timeout,
            )
        except requests.RequestException:
            pass  # 쿠키 확보 실패해도 API 호출은 시도한다.
        self._primed_for = keyword

    def _fetch_page(self, keyword: str, page: int, sort: str) -> dict:
        self._prime(keyword)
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
        headers = {"Referer": self._referer_for(keyword)}
        last_err: str = "알 수 없는 오류"
        for attempt in range(1, self.max_retries + 1):
            if attempt > 1:
                # 재시도 전 점진적 백오프 후 쿠키를 다시 확보한다.
                time.sleep(self.delay * (attempt - 1))
                self._primed_for = None
                self._prime(keyword)
            try:
                resp = self.session.get(
                    SEARCH_API, params=params, headers=headers,
                    timeout=self.timeout,
                )
            except requests.RequestException as exc:
                last_err = f"네트워크 오류: {exc}"
                continue

            if resp.status_code == 200:
                try:
                    return resp.json()
                except ValueError:
                    last_err = (
                        "응답을 JSON으로 파싱하지 못했습니다 "
                        "(차단 페이지가 반환되었을 수 있습니다)."
                    )
                    continue

            last_err = (
                f"상태코드 {resp.status_code} (봇 차단 가능성). "
                f"keyword={keyword!r} page={page}"
            )
            if resp.status_code not in RETRYABLE_STATUS:
                break

        raise ScrapeError(f"검색 요청에 실패했습니다: {last_err}")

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
