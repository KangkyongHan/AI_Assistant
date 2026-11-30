"""SQLite(로컬) 및 PostgreSQL(Neon 클라우드) 겸용 메모, 할 일, 리마인드 저장소 모듈."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

KST = ZoneInfo("Asia/Seoul")


def now_kst_str() -> str:
    return datetime.now(KST).strftime("%Y-%m-%d %H:%M:%S")


class Storage:
    def __init__(self, db_path: Path, database_url: str = "") -> None:
        self.db_path = db_path
        self.database_url = database_url.strip()
        self.is_postgres = bool(self.database_url)
        if not self.is_postgres:
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    @property
    def backend_name(self) -> str:
        return "PostgreSQL (Neon)" if self.is_postgres else "SQLite (로컬)"

    def _sql(self, query: str) -> str:
        return query.replace("?", "%s") if self.is_postgres else query

    @contextmanager
    def _connect(self) -> Iterator[Any]:
        if self.is_postgres:
            import psycopg
            from psycopg.rows import dict_row

            with psycopg.connect(self.database_url, row_factory=dict_row) as conn:
                yield conn
            return

        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    def _init_db(self) -> None:
        pk_type = "SERIAL PRIMARY KEY" if self.is_postgres else "INTEGER PRIMARY KEY AUTOINCREMENT"
        statements = [
            f"""
            CREATE TABLE IF NOT EXISTS notes (
                id {pk_type},
                content TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
            """,
            f"""
            CREATE TABLE IF NOT EXISTS todos (
                id {pk_type},
                title TEXT NOT NULL,
                is_done INTEGER NOT NULL DEFAULT 0,
                due_at TEXT DEFAULT '',
                created_at TEXT NOT NULL
            )
            """,
            f"""
            CREATE TABLE IF NOT EXISTS reminders (
                id {pk_type},
                message TEXT NOT NULL,
                remind_at TEXT NOT NULL,
                channel_id BIGINT NOT NULL,
                is_sent INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL
            )
            """,
        ]
        with self._connect() as conn:
            for stmt in statements:
                conn.execute(stmt)

    def _insert_returning_id(self, conn: Any, query: str, params: tuple[Any, ...]) -> int:
        if self.is_postgres:
            row = conn.execute(self._sql(f"{query} RETURNING id"), params).fetchone()
            return int(row["id"])
        cur = conn.execute(query, params)
        return int(cur.lastrowid)

    # --- 메모 (Notes) ---
    def add_note(self, content: str) -> int:
        with self._connect() as conn:
            return self._insert_returning_id(
                conn,
                "INSERT INTO notes (content, created_at) VALUES (?, ?)",
                (content.strip(), now_kst_str()),
            )

    def list_notes(self, limit: int = 10) -> list[dict[str, Any]]:
        safe_limit = max(1, min(int(limit), 50))
        with self._connect() as conn:
            rows = conn.execute(
                self._sql("SELECT id, content, created_at FROM notes ORDER BY id DESC LIMIT ?"),
                (safe_limit,),
            ).fetchall()
            return [dict(r) for r in rows]

    # --- 할 일 (To-dos) ---
    def add_todo(self, title: str, due_at: str = "") -> int:
        with self._connect() as conn:
            return self._insert_returning_id(
                conn,
                "INSERT INTO todos (title, is_done, due_at, created_at) VALUES (?, 0, ?, ?)",
                (title.strip(), due_at.strip(), now_kst_str()),
            )

    def list_todos(self, include_done: bool = False) -> list[dict[str, Any]]:
        query = "SELECT id, title, is_done, due_at, created_at FROM todos"
        if not include_done:
            query += " WHERE is_done = 0"
        query += " ORDER BY id ASC"
        with self._connect() as conn:
            rows = conn.execute(query).fetchall()
            return [dict(r) for r in rows]

    def complete_todo(self, todo_id: int) -> bool:
        with self._connect() as conn:
            cur = conn.execute(
                self._sql("UPDATE todos SET is_done = 1 WHERE id = ? AND is_done = 0"),
                (todo_id,),
            )
            return cur.rowcount > 0

    # --- 리마인드 (Reminders) ---
    @staticmethod
    def normalize_remind_at(raw: str) -> str:
        """다양한 날짜/시각 입력을 'YYYY-MM-DD HH:MM:SS' 형식으로 정규화합니다."""
        cleaned = raw.strip().replace("T", " ").replace("/", "-")
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"):
            try:
                return datetime.strptime(cleaned, fmt).strftime("%Y-%m-%d %H:%M:%S")
            except ValueError:
                continue
        raise ValueError(
            f"날짜/시각 형식이 올바르지 않습니다: {raw!r} (예: 2026-12-01 09:00:00)"
        )

    def add_reminder(self, message: str, remind_at: str, channel_id: int) -> int:
        normalized = self.normalize_remind_at(remind_at)
        with self._connect() as conn:
            return self._insert_returning_id(
                conn,
                """
                INSERT INTO reminders (message, remind_at, channel_id, is_sent, created_at)
                VALUES (?, ?, ?, 0, ?)
                """,
                (message.strip(), normalized, channel_id, now_kst_str()),
            )

    def list_pending_reminders(self) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT id, message, remind_at, channel_id
                FROM reminders
                WHERE is_sent = 0
                ORDER BY remind_at ASC
                """
            ).fetchall()
            return [dict(r) for r in rows]

    def get_due_reminders(self, now_str: str | None = None) -> list[dict[str, Any]]:
        target_time = now_str or now_kst_str()
        with self._connect() as conn:
            rows = conn.execute(
                self._sql(
                    """
                    SELECT id, message, remind_at, channel_id
                    FROM reminders
                    WHERE is_sent = 0 AND remind_at <= ?
                    ORDER BY remind_at ASC
                    """
                ),
                (target_time,),
            ).fetchall()
            return [dict(r) for r in rows]

    def mark_reminder_sent(self, reminder_id: int) -> None:
        with self._connect() as conn:
            conn.execute(
                self._sql("UPDATE reminders SET is_sent = 1 WHERE id = ?"),
                (reminder_id,),
            )
