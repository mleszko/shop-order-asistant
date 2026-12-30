from __future__ import annotations

import sqlite3
from contextlib import closing
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Iterable, Literal, NamedTuple


class OrderLine(NamedTuple):
    kind: Literal["ZD", "PZ"]
    document_id: int
    line_id: int
    warehouse_id: int
    product_id: int
    supplier_id: int | None
    issued_on: date
    qty: Decimal


def save_order_history(path: Path, lines: Iterable[OrderLine]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.touch(mode=0o600, exist_ok=True)
    observed_at = datetime.now().astimezone().isoformat(timespec="seconds")
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("""
            CREATE TABLE IF NOT EXISTS order_lines (
                kind TEXT NOT NULL CHECK(kind IN ('ZD','PZ')),
                document_id INTEGER NOT NULL, line_id INTEGER NOT NULL,
                warehouse_id INTEGER NOT NULL, product_id INTEGER NOT NULL,
                supplier_id INTEGER, issued_on TEXT NOT NULL, qty NUMERIC NOT NULL,
                last_seen TEXT NOT NULL, PRIMARY KEY(kind, document_id, line_id)
            )
        """)
        db.executemany("""
            INSERT INTO order_lines VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(kind, document_id, line_id) DO UPDATE SET
                warehouse_id=excluded.warehouse_id, product_id=excluded.product_id,
                supplier_id=excluded.supplier_id, issued_on=excluded.issued_on,
                qty=excluded.qty, last_seen=excluded.last_seen
        """, (
            (*line[:6], line.issued_on.isoformat(), str(line.qty), observed_at)
            for line in lines
        ))
