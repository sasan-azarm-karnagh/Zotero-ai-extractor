"""Durable, local-only state for resumable batch processing."""
from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

RETRYABLE_STATUSES = {"API_ERROR", "API_TIMEOUT", "RATE_LIMITED", "SERVER_ERROR", "RETRY_PENDING"}
TERMINAL_STATUSES = {"SUCCESS", "IMPORTED", "IMPORTED_WITH_HUMAN_REVIEW_NOTES", "REVIEW_REQUIRED", "FAILED_PERMANENT", "OUT_OF_SCOPE"}


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


class ProcessingState:
    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._initialize()

    @contextmanager
    def _connection(self) -> Iterator[sqlite3.Connection]:
        connection = sqlite3.connect(self.path)
        connection.row_factory = sqlite3.Row
        try:
            yield connection
            connection.commit()
        finally:
            connection.close()

    def _initialize(self) -> None:
        with self._connection() as conn:
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS articles (
                    study_id TEXT PRIMARY KEY, attachment_key TEXT, status TEXT NOT NULL,
                    current_stage TEXT, retry_count INTEGER NOT NULL DEFAULT 0,
                    next_retry_at TEXT, last_error TEXT, error_type TEXT, http_status INTEGER,
                    extraction_checkpoint TEXT, audit_checkpoint TEXT, import_status TEXT,
                    expected_treatment_ids TEXT NOT NULL DEFAULT '[]', updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS processing_attempts (
                    id INTEGER PRIMARY KEY, study_id TEXT NOT NULL, stage TEXT NOT NULL,
                    attempt_number INTEGER NOT NULL, outcome TEXT NOT NULL, error_type TEXT,
                    http_status INTEGER, retry_delay_seconds REAL, started_at TEXT NOT NULL,
                    finished_at TEXT NOT NULL, error_message TEXT
                );
            """)

    def upsert(self, study_id: str, status: str, **values: Any) -> None:
        columns = {"study_id": study_id, "status": status, "updated_at": utc_now(), **values}
        if "expected_treatment_ids" in columns and not isinstance(columns["expected_treatment_ids"], str):
            columns["expected_treatment_ids"] = json.dumps(columns["expected_treatment_ids"])
        names = ", ".join(columns)
        placeholders = ", ".join("?" for _ in columns)
        updates = ", ".join(f"{name}=excluded.{name}" for name in columns if name != "study_id")
        with self._connection() as conn:
            conn.execute(f"INSERT INTO articles ({names}) VALUES ({placeholders}) ON CONFLICT(study_id) DO UPDATE SET {updates}", tuple(columns.values()))

    def article(self, study_id: str) -> dict[str, Any] | None:
        with self._connection() as conn:
            row = conn.execute("SELECT * FROM articles WHERE study_id=?", (study_id,)).fetchone()
        return dict(row) if row else None

    def articles(self) -> list[dict[str, Any]]:
        """Return all article state records for explicit workbook reconciliation."""
        with self._connection() as conn:
            rows = conn.execute("SELECT * FROM articles ORDER BY study_id").fetchall()
        return [dict(row) for row in rows]

    def eligible(self, *, retry_failed: bool = False, resume: bool = False, include_review: bool = False, limit: int | None = None) -> list[dict[str, Any]]:
        statuses = RETRYABLE_STATUSES if retry_failed else ({"PROCESSING"} | RETRYABLE_STATUSES if resume else set())
        if resume and include_review:
            statuses = set(statuses) | {"REVIEW_REQUIRED"}
        if not statuses:
            return []
        placeholders = ",".join("?" for _ in statuses)
        query = f"SELECT * FROM articles WHERE status IN ({placeholders}) AND (next_retry_at IS NULL OR next_retry_at <= ?) ORDER BY updated_at"
        with self._connection() as conn:
            rows = [dict(row) for row in conn.execute(query, (*statuses, utc_now())).fetchall()]
        return rows[:limit] if limit else rows

    def record_attempt(self, study_id: str, stage: str, attempt_number: int, outcome: str, *, error_type: str | None = None, http_status: int | None = None, retry_delay_seconds: float | None = None, error_message: str | None = None) -> None:
        now = utc_now()
        with self._connection() as conn:
            conn.execute("INSERT INTO processing_attempts (study_id,stage,attempt_number,outcome,error_type,http_status,retry_delay_seconds,started_at,finished_at,error_message) VALUES (?,?,?,?,?,?,?,?,?,?)", (study_id, stage, attempt_number, outcome, error_type, http_status, retry_delay_seconds, now, now, error_message))

    def status_counts(self) -> dict[str, int]:
        with self._connection() as conn:
            rows = conn.execute("SELECT status, COUNT(*) AS count FROM articles GROUP BY status ORDER BY status").fetchall()
        return {row["status"]: row["count"] for row in rows}
