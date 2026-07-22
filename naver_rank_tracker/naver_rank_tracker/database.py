"""순위 추적 이력을 저장하는 SQLite 데이터베이스 계층."""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator, Optional

SCHEMA = """
CREATE TABLE IF NOT EXISTS targets (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    label       TEXT    NOT NULL,
    keyword     TEXT    NOT NULL,
    mall_name   TEXT,
    product_id  TEXT,
    title_query TEXT,
    created_at  TEXT    NOT NULL,
    UNIQUE(keyword, mall_name, product_id, title_query)
);

CREATE TABLE IF NOT EXISTS rankings (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    target_id    INTEGER NOT NULL REFERENCES targets(id) ON DELETE CASCADE,
    checked_at   TEXT    NOT NULL,
    rank         INTEGER,
    page         INTEGER,
    matched_id   TEXT,
    matched_title TEXT,
    price        INTEGER
);

CREATE INDEX IF NOT EXISTS idx_rankings_target
    ON rankings(target_id, checked_at);
"""


def _utcnow() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Database:
    """추적 대상과 순위 이력을 관리한다."""

    def __init__(self, path: str | Path = "naver_ranks.db") -> None:
        self.path = str(path)
        self._conn = sqlite3.connect(self.path)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA foreign_keys = ON")
        self._conn.executescript(SCHEMA)
        self._conn.commit()

    def close(self) -> None:
        self._conn.close()

    def __enter__(self) -> "Database":
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    @contextmanager
    def _tx(self) -> Iterator[sqlite3.Connection]:
        try:
            yield self._conn
            self._conn.commit()
        except Exception:
            self._conn.rollback()
            raise

    # -- 추적 대상 -----------------------------------------------------

    def add_target(
        self,
        *,
        label: str,
        keyword: str,
        mall_name: Optional[str] = None,
        product_id: Optional[str] = None,
        title_query: Optional[str] = None,
    ) -> int:
        """추적 대상을 등록(또는 기존 대상 조회)하고 id를 반환한다."""
        with self._tx() as conn:
            cur = conn.execute(
                """INSERT OR IGNORE INTO targets
                   (label, keyword, mall_name, product_id, title_query, created_at)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (label, keyword, mall_name, product_id, title_query, _utcnow()),
            )
            if cur.lastrowid and cur.rowcount:
                return cur.lastrowid
            row = conn.execute(
                """SELECT id FROM targets
                   WHERE keyword IS ? AND mall_name IS ?
                     AND product_id IS ? AND title_query IS ?""",
                (keyword, mall_name, product_id, title_query),
            ).fetchone()
            return row["id"]

    def list_targets(self) -> list[sqlite3.Row]:
        return self._conn.execute(
            "SELECT * FROM targets ORDER BY id"
        ).fetchall()

    def get_target(self, target_id: int) -> Optional[sqlite3.Row]:
        return self._conn.execute(
            "SELECT * FROM targets WHERE id = ?", (target_id,)
        ).fetchone()

    def remove_target(self, target_id: int) -> None:
        with self._tx() as conn:
            conn.execute("DELETE FROM targets WHERE id = ?", (target_id,))

    # -- 순위 기록 -----------------------------------------------------

    def record_rank(
        self,
        target_id: int,
        *,
        rank: Optional[int],
        page: Optional[int] = None,
        matched_id: Optional[str] = None,
        matched_title: Optional[str] = None,
        price: Optional[int] = None,
    ) -> int:
        """한 번의 순위 조회 결과를 기록한다. rank=None 은 미노출을 의미한다."""
        with self._tx() as conn:
            cur = conn.execute(
                """INSERT INTO rankings
                   (target_id, checked_at, rank, page,
                    matched_id, matched_title, price)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (target_id, _utcnow(), rank, page,
                 matched_id, matched_title, price),
            )
            return cur.lastrowid

    def history(
        self, target_id: int, *, limit: Optional[int] = None
    ) -> list[sqlite3.Row]:
        sql = (
            "SELECT * FROM rankings WHERE target_id = ? "
            "ORDER BY checked_at DESC"
        )
        params: tuple = (target_id,)
        if limit:
            sql += " LIMIT ?"
            params += (limit,)
        return self._conn.execute(sql, params).fetchall()

    def latest_ranks(self) -> list[sqlite3.Row]:
        """모든 대상의 가장 최근 순위를 반환한다."""
        return self._conn.execute(
            """SELECT t.id AS target_id, t.label, t.keyword,
                      r.rank, r.checked_at, r.matched_title, r.price
               FROM targets t
               LEFT JOIN rankings r ON r.id = (
                   SELECT id FROM rankings
                   WHERE target_id = t.id
                   ORDER BY checked_at DESC LIMIT 1
               )
               ORDER BY t.id"""
        ).fetchall()
