"""SQLite storage with idempotent upserts (safe to re-run every day)."""

from __future__ import annotations

import sqlite3
from datetime import date
from pathlib import Path
from typing import Iterable

from .models import Transaction

_SCHEMA = """
CREATE TABLE IF NOT EXISTS transactions (
    id          TEXT PRIMARY KEY,
    date        TEXT NOT NULL,
    account     TEXT NOT NULL,
    description TEXT NOT NULL,
    amount      REAL NOT NULL,
    currency    TEXT NOT NULL,
    category    TEXT NOT NULL,
    source      TEXT,
    raw         TEXT,
    created_at  TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_transactions_date ON transactions(date);
CREATE INDEX IF NOT EXISTS idx_transactions_account ON transactions(account);
CREATE INDEX IF NOT EXISTS idx_transactions_category ON transactions(category);
"""


class SqliteStore:
    def __init__(self, path: str):
        self.path = str(path)
        Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(self.path)
        self._conn.row_factory = sqlite3.Row
        self._conn.executescript(_SCHEMA)
        self._conn.commit()

    def close(self) -> None:
        self._conn.close()

    def __enter__(self) -> "SqliteStore":
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def upsert_many(self, transactions: Iterable[Transaction]) -> tuple[int, int]:
        rows = [
            (
                tx.id,
                tx.date.isoformat(),
                tx.account,
                tx.description,
                round(tx.amount, 2),
                tx.currency,
                tx.category,
                tx.source,
                tx.raw,
            )
            for tx in transactions
        ]
        if not rows:
            return 0, 0
        before = self.count()
        self._conn.executemany(
            """
            INSERT OR IGNORE INTO transactions
                (id, date, account, description, amount, currency, category, source, raw)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            rows,
        )
        self._conn.commit()
        added = self.count() - before
        return added, len(rows) - added

    def update_category(self, tx_id: str, category: str) -> None:
        self._conn.execute(
            "UPDATE transactions SET category = ? WHERE id = ?", (category, tx_id)
        )
        self._conn.commit()

    def all(
        self,
        account: str | None = None,
        start: date | None = None,
        end: date | None = None,
    ) -> list[Transaction]:
        query = "SELECT * FROM transactions WHERE 1=1"
        params: list[str] = []
        if account:
            query += " AND account = ?"
            params.append(account)
        if start:
            query += " AND date >= ?"
            params.append(start.isoformat())
        if end:
            query += " AND date <= ?"
            params.append(end.isoformat())
        query += " ORDER BY date ASC, account ASC"
        rows = self._conn.execute(query, params).fetchall()
        return [
            Transaction(
                id=row["id"],
                date=date.fromisoformat(row["date"]),
                description=row["description"],
                amount=row["amount"],
                currency=row["currency"],
                account=row["account"],
                category=row["category"],
                source=row["source"] or "",
                raw=row["raw"] or "",
            )
            for row in rows
        ]

    def count(self) -> int:
        return int(self._conn.execute("SELECT COUNT(*) FROM transactions").fetchone()[0])

    def clear(self) -> None:
        self._conn.execute("DELETE FROM transactions")
        self._conn.commit()
