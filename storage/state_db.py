from __future__ import annotations

import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path
from typing import Iterator, Sequence


class RunLock:
    """Create an exclusive lockfile and release it in finally."""

    def __init__(self, lock_path: str | Path) -> None:
        self.lock_path = Path(lock_path)

    @contextmanager
    def acquire(self) -> Iterator[None]:
        self.lock_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            fd = os.open(self.lock_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except FileExistsError as exc:
            raise RuntimeError(f"Another run is active (lockfile: {self.lock_path})") from exc

        try:
            os.write(fd, f"{os.getpid()}\n".encode("utf-8"))
            yield
        finally:
            os.close(fd)
            try:
                self.lock_path.unlink()
            except FileNotFoundError:
                pass


class StateDB:
    def __init__(self, db_path: str | Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.db_path)
        connection.row_factory = sqlite3.Row
        return connection

    def initialize(self) -> None:
        with self._connect() as connection:
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS recommendations (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    run_date TEXT NOT NULL,
                    run_timestamp TEXT NOT NULL,
                    sku TEXT NOT NULL,
                    recommended_qty INTEGER NOT NULL,
                    status TEXT NOT NULL
                )
                """
            )
            connection.execute(
                "CREATE INDEX IF NOT EXISTS idx_recommendations_sku_time ON recommendations(sku, run_timestamp)"
            )

    def record_recommendations(
        self,
        rows: Sequence[tuple[str, str, str, int, str]],
    ) -> None:
        """Rows: (run_date, run_timestamp, sku, recommended_qty, status)."""

        with self._connect() as connection:
            connection.executemany(
                """
                INSERT INTO recommendations
                    (run_date, run_timestamp, sku, recommended_qty, status)
                VALUES (?, ?, ?, ?, ?)
                """,
                rows,
            )

    def is_recently_recommended(self, sku: str, now: datetime | None = None) -> bool:
        current = now or datetime.now()
        cutoff = current - timedelta(hours=48)

        with self._connect() as connection:
            row = connection.execute(
                """
                SELECT 1
                FROM recommendations
                WHERE sku = ? AND run_timestamp >= ?
                LIMIT 1
                """,
                (sku, cutoff.isoformat(timespec="microseconds")),
            ).fetchone()
        return row is not None

    def was_report_sent_today(self, run_date: str | None = None) -> bool:
        date_value = run_date or datetime.now().date().isoformat()
        with self._connect() as connection:
            row = connection.execute(
                """
                SELECT 1
                FROM recommendations
                WHERE run_date = ? AND status = 'SENT'
                LIMIT 1
                """,
                (date_value,),
            ).fetchone()
        return row is not None

    def mark_report_sent(self, run_date: str | None = None) -> None:
        date_value = run_date or datetime.now().date().isoformat()
        timestamp = datetime.now().isoformat(timespec="microseconds")
        self.record_recommendations([(date_value, timestamp, "__REPORT__", 0, "SENT")])
