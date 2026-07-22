"""네이버 쇼핑 순위 추적기 커맨드라인 인터페이스.

사용 예::

    # 한 번 검색해서 순위 확인 (저장 안 함)
    python -m naver_rank_tracker search "무선 이어폰" --mall "샘플몰"

    # targets.json 에 정의된 대상들을 조회하고 DB에 기록
    python -m naver_rank_tracker track --config targets.json

    # 특정 대상의 순위 이력 보기
    python -m naver_rank_tracker history --db naver_ranks.db --target 1
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from tabulate import tabulate

from .database import Database
from .excel import ExcelColumns, update_workbook
from .scraper import NaverShoppingScraper, ScrapeError
from .tracker import RankTracker, TrackTarget


MIN_DELAY = 20.0


def _delay_arg(value: str) -> float:
    """--delay 값을 검증한다. 봇 차단 방지를 위해 최소 20초를 강제한다."""
    try:
        delay = float(value)
    except ValueError:
        raise argparse.ArgumentTypeError(f"숫자가 아닙니다: {value!r}")
    if delay < MIN_DELAY:
        raise argparse.ArgumentTypeError(
            f"--delay 는 최소 {MIN_DELAY:g}초 이상이어야 합니다 (입력값: {delay:g})."
        )
    return delay


def _load_targets(config_path: str) -> list[TrackTarget]:
    data = json.loads(Path(config_path).read_text(encoding="utf-8"))
    items = data.get("targets", data) if isinstance(data, dict) else data
    targets = []
    for item in items:
        targets.append(
            TrackTarget(
                label=item.get("label") or item["keyword"],
                keyword=item["keyword"],
                mall_name=item.get("mall_name"),
                product_id=item.get("product_id"),
                title_query=item.get("title_query"),
            )
        )
    return targets


def _cmd_search(args: argparse.Namespace) -> int:
    scraper = NaverShoppingScraper(delay=args.delay)
    try:
        products = scraper.search(args.keyword, max_rank=args.max_rank)
    except ScrapeError as exc:
        print(f"[오류] {exc}", file=sys.stderr)
        return 1

    if args.mall or args.title:
        target = TrackTarget(
            label=args.keyword,
            keyword=args.keyword,
            mall_name=args.mall,
            title_query=args.title,
        )
        products = [p for p in products if target.matches(p)]

    if not products:
        print("검색 결과가 없습니다 (또는 조건에 맞는 상품이 없습니다).")
        return 0

    rows = [
        (p.rank, p.title[:40], p.mall_name,
         f"{p.price:,}" if p.price else "-")
        for p in products[: args.limit]
    ]
    print(tabulate(rows, headers=["순위", "상품명", "몰", "가격"]))
    return 0


def _cmd_track(args: argparse.Namespace) -> int:
    targets = _load_targets(args.config)
    if not targets:
        print("추적 대상이 없습니다. config 파일을 확인하세요.", file=sys.stderr)
        return 1

    scraper = NaverShoppingScraper(delay=args.delay)
    with Database(args.db) as db:
        tracker = RankTracker(db, scraper)
        rows = []
        for target in targets:
            try:
                result = tracker.check_and_store(target, max_rank=args.max_rank)
            except ScrapeError as exc:
                print(f"[오류] {target.label}: {exc}", file=sys.stderr)
                rows.append((target.label, target.keyword, "조회실패", "-"))
                continue
            rank = str(result.rank) if result.found else "미노출"
            page = str(result.page) if result.found else "-"
            rows.append((target.label, target.keyword, rank, page))
    print(tabulate(rows, headers=["라벨", "키워드", "순위", "페이지"]))
    return 0


def _cmd_history(args: argparse.Namespace) -> int:
    with Database(args.db) as db:
        if args.target is None:
            rows = [
                (r["target_id"], r["label"], r["keyword"],
                 r["rank"] if r["rank"] is not None else "미노출",
                 r["checked_at"] or "-")
                for r in db.latest_ranks()
            ]
            print(tabulate(
                rows, headers=["ID", "라벨", "키워드", "최근순위", "조회시각"]
            ))
        else:
            target = db.get_target(args.target)
            if not target:
                print(f"대상 ID {args.target} 을 찾을 수 없습니다.", file=sys.stderr)
                return 1
            print(f"# {target['label']} ({target['keyword']})")
            rows = [
                (r["checked_at"],
                 r["rank"] if r["rank"] is not None else "미노출",
                 r["page"] or "-", r["matched_title"] or "-")
                for r in db.history(args.target, limit=args.limit)
            ]
            print(tabulate(
                rows, headers=["조회시각", "순위", "페이지", "상품명"]
            ))
    return 0


def _cmd_excel(args: argparse.Namespace) -> int:
    scraper = NaverShoppingScraper(delay=args.delay)
    columns = ExcelColumns(
        mid=args.mid_col,
        keyword=args.keyword_col,
        rank=args.rank_col,
        checked_at=args.checked_col,
    )

    def _progress(res) -> None:
        if res.status == "ok":
            state = f"{res.rank}위"
        elif res.status == "not_found":
            state = "미노출"
        elif res.status == "skipped":
            state = f"건너뜀 ({res.message})"
        else:
            state = f"오류 ({res.message})"
        print(f"  행 {res.row}: [{res.keyword}] MID={res.mid} → {state}")

    db_ctx = Database(args.db) if args.db else None
    try:
        tracker = RankTracker(
            db_ctx if db_ctx else Database(":memory:"), scraper
        )
        try:
            results = update_workbook(
                args.path,
                tracker,
                sheet=args.sheet,
                columns=columns,
                header_row=args.header_row,
                max_rank=args.max_rank,
                db_target_store=bool(args.db),
                limit=args.limit,
                progress=_progress,
            )
        except (KeyError, FileNotFoundError) as exc:
            print(f"[오류] {exc}", file=sys.stderr)
            return 1
    finally:
        if db_ctx:
            db_ctx.close()

    ok = sum(1 for r in results if r.status == "ok")
    nf = sum(1 for r in results if r.status == "not_found")
    err = sum(1 for r in results if r.status == "error")
    skip = sum(1 for r in results if r.status == "skipped")
    print(
        f"\n완료: 총 {len(results)}행 처리 "
        f"(순위확인 {ok} / 미노출 {nf} / 조회실패 {err} / 건너뜀 {skip})"
    )
    print(f"저장됨: {args.path}")
    return 1 if err else 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="naver_rank_tracker",
        description="네이버 쇼핑 키워드 순위 추적기",
    )
    parser.add_argument("--delay", type=_delay_arg, default=20.0,
                        help="요청 간 지연(초). 봇 차단 방지를 위해 최소 20초. 기본 20")
    parser.add_argument("--max-rank", type=int, default=200,
                        help="최대 조회 순위. 기본 200")
    sub = parser.add_subparsers(dest="command", required=True)

    p_search = sub.add_parser("search", help="키워드로 검색 결과/순위 조회")
    p_search.add_argument("keyword")
    p_search.add_argument("--mall", help="몰명으로 필터")
    p_search.add_argument("--title", help="상품명 키워드로 필터")
    p_search.add_argument("--limit", type=int, default=40,
                          help="출력할 최대 행 수")
    p_search.set_defaults(func=_cmd_search)

    p_track = sub.add_parser("track", help="config의 대상들을 조회하고 DB에 기록")
    p_track.add_argument("--config", required=True, help="targets.json 경로")
    p_track.add_argument("--db", default="naver_ranks.db")
    p_track.set_defaults(func=_cmd_track)

    p_hist = sub.add_parser("history", help="저장된 순위 이력 조회")
    p_hist.add_argument("--db", default="naver_ranks.db")
    p_hist.add_argument("--target", type=int, help="대상 ID (생략 시 전체 요약)")
    p_hist.add_argument("--limit", type=int, default=30)
    p_hist.set_defaults(func=_cmd_history)

    p_excel = sub.add_parser(
        "excel", help="엑셀 순위추적 시트를 읽어 순위를 채워 저장")
    p_excel.add_argument("path", help="대상 .xlsx 파일 경로")
    p_excel.add_argument("--sheet", default="순위추적",
                         help="대상 시트 이름 (기본: 순위추적)")
    p_excel.add_argument("--mid-col", default="MID", help="MID 열 이름")
    p_excel.add_argument("--keyword-col", default="키워드", help="키워드 열 이름")
    p_excel.add_argument("--rank-col", default="순위",
                         help="순위를 기록할 열 이름")
    p_excel.add_argument("--checked-col", default=None,
                         help="조회시각을 기록할 열 이름 (선택)")
    p_excel.add_argument("--header-row", type=int, default=None,
                         help="헤더가 있는 행 번호 (생략 시 자동 감지)")
    p_excel.add_argument("--db", default=None,
                         help="지정 시 순위 이력을 이 SQLite DB에도 저장")
    p_excel.add_argument("--limit", type=int, default=None,
                         help="처리할 최대 행 수 (예: 1이면 최상단 1개만 테스트)")
    p_excel.set_defaults(func=_cmd_excel)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
