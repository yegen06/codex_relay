from __future__ import annotations

import sqlite3
from pathlib import Path

from codex_relay.models import BackgroundJob, LongJob, LongJobAttempt, StoredMessage


class RelayStore:
    def __init__(self, path: str | Path) -> None:
        self._path = Path(path)
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        return sqlite3.connect(self._path)

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                create table if not exists sessions (
                    id integer primary key autoincrement,
                    chat_id text not null unique,
                    summary text not null default '',
                    created_at text not null default current_timestamp,
                    updated_at text not null default current_timestamp
                );

                create table if not exists messages (
                    id integer primary key autoincrement,
                    session_id integer not null,
                    role text not null,
                    content text not null,
                    feishu_message_id text,
                    created_at text not null default current_timestamp
                );

                create table if not exists processed_events (
                    event_id text primary key,
                    chat_id text not null,
                    created_at text not null default current_timestamp
                );

                create table if not exists memories (
                    key text primary key,
                    value text not null,
                    updated_at text not null default current_timestamp
                );

                create table if not exists jobs (
                    id integer primary key autoincrement,
                    chat_id text not null,
                    prompt text not null,
                    source_message_id text,
                    status text not null,
                    result_text text not null default '',
                    error_text text not null default '',
                    created_at text not null default current_timestamp,
                    updated_at text not null default current_timestamp,
                    finished_at text
                );

                create table if not exists long_jobs (
                    id integer primary key autoincrement,
                    chat_id text not null,
                    prompt text not null,
                    source_message_id text,
                    status text not null,
                    result_text text not null default '',
                    error_text text not null default '',
                    max_attempts integer not null,
                    created_at text not null default current_timestamp,
                    updated_at text not null default current_timestamp,
                    finished_at text
                );

                create table if not exists long_job_attempts (
                    id integer primary key autoincrement,
                    long_job_id integer not null,
                    attempt_number integer not null,
                    status text not null,
                    result_text text not null default '',
                    error_text text not null default '',
                    created_at text not null default current_timestamp,
                    updated_at text not null default current_timestamp,
                    finished_at text,
                    foreign key (long_job_id) references long_jobs(id)
                );
                """
            )
            columns = {
                row[1]
                for row in conn.execute("pragma table_info(sessions)").fetchall()
            }
            if "summary" not in columns:
                conn.execute("alter table sessions add column summary text not null default ''")

    def get_or_create_session(self, chat_id: str) -> int:
        with self._connect() as conn:
            row = conn.execute(
                "select id from sessions where chat_id = ?",
                (chat_id,),
            ).fetchone()
            if row is not None:
                return int(row[0])

            cursor = conn.execute(
                "insert into sessions (chat_id) values (?)",
                (chat_id,),
            )
            return int(cursor.lastrowid)

    def add_message(
        self,
        session_id: int,
        role: str,
        content: str,
        feishu_message_id: str | None = None,
    ) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                insert into messages (session_id, role, content, feishu_message_id)
                values (?, ?, ?, ?)
                """,
                (session_id, role, content, feishu_message_id),
            )

    def list_recent_messages(self, chat_id: str, max_turns: int) -> list[StoredMessage]:
        limit = max(1, max_turns) * 2
        with self._connect() as conn:
            rows = conn.execute(
                """
                select messages.role, messages.content, messages.created_at
                from messages
                join sessions on sessions.id = messages.session_id
                where sessions.chat_id = ?
                order by messages.id desc
                limit ?
                """,
                (chat_id, limit),
            ).fetchall()

        return [
            StoredMessage(role=row[0], content=row[1], created_at=row[2])
            for row in reversed(rows)
        ]

    def is_event_processed(self, event_id: str) -> bool:
        with self._connect() as conn:
            row = conn.execute(
                "select 1 from processed_events where event_id = ?",
                (event_id,),
            ).fetchone()
        return row is not None

    def mark_event_processed(self, event_id: str, chat_id: str) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                insert or ignore into processed_events (event_id, chat_id)
                values (?, ?)
                """,
                (event_id, chat_id),
            )

    def get_session_summary(self, chat_id: str) -> str:
        with self._connect() as conn:
            row = conn.execute(
                "select summary from sessions where chat_id = ?",
                (chat_id,),
            ).fetchone()
        return "" if row is None else str(row[0])

    def set_session_summary(self, chat_id: str, summary: str) -> None:
        session_id = self.get_or_create_session(chat_id)
        with self._connect() as conn:
            conn.execute(
                """
                update sessions
                set summary = ?, updated_at = current_timestamp
                where id = ?
                """,
                (summary, session_id),
            )

    def list_memories(self) -> list[tuple[str, str]]:
        with self._connect() as conn:
            rows = conn.execute(
                "select key, value from memories order by key"
            ).fetchall()
        return [(str(row[0]), str(row[1])) for row in rows]

    def set_memory(self, key: str, value: str) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                insert into memories (key, value, updated_at)
                values (?, ?, current_timestamp)
                on conflict(key) do update set
                    value = excluded.value,
                    updated_at = current_timestamp
                """,
                (key, value),
            )

    def create_job(
        self,
        chat_id: str,
        prompt: str,
        source_message_id: str | None = None,
    ) -> int:
        with self._connect() as conn:
            cursor = conn.execute(
                """
                insert into jobs (chat_id, prompt, source_message_id, status)
                values (?, ?, ?, 'running')
                """,
                (chat_id, prompt, source_message_id),
            )
            return int(cursor.lastrowid)

    def update_job(
        self,
        job_id: int,
        status: str,
        result_text: str = "",
        error_text: str = "",
        finished: bool = False,
    ) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                update jobs
                set status = ?,
                    result_text = ?,
                    error_text = ?,
                    updated_at = current_timestamp,
                    finished_at = case when ? then current_timestamp else finished_at end
                where id = ?
                """,
                (status, result_text, error_text, bool(finished), job_id),
            )

    def get_job(self, job_id: int) -> BackgroundJob | None:
        with self._connect() as conn:
            row = conn.execute(
                """
                select id, chat_id, prompt, source_message_id, status, result_text,
                       error_text, created_at, updated_at, finished_at
                from jobs
                where id = ?
                """,
                (job_id,),
            ).fetchone()
        return None if row is None else _background_job_from_row(row)

    def list_jobs(self, chat_id: str, limit: int = 10) -> list[BackgroundJob]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                select id, chat_id, prompt, source_message_id, status, result_text,
                       error_text, created_at, updated_at, finished_at
                from jobs
                where chat_id = ?
                order by id desc
                limit ?
                """,
                (chat_id, max(1, limit)),
            ).fetchall()
        return [_background_job_from_row(row) for row in rows]

    def mark_running_jobs_failed(self, error_text: str) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                update jobs
                set status = 'failed',
                    error_text = ?,
                    updated_at = current_timestamp,
                    finished_at = current_timestamp
                where status = 'running'
                """,
                (error_text,),
            )

    def create_long_job(
        self,
        chat_id: str,
        prompt: str,
        source_message_id: str | None = None,
        max_attempts: int = 3,
    ) -> int:
        with self._connect() as conn:
            cursor = conn.execute(
                """
                insert into long_jobs (
                    chat_id, prompt, source_message_id, status, max_attempts
                )
                values (?, ?, ?, 'running', ?)
                """,
                (chat_id, prompt, source_message_id, max(1, int(max_attempts))),
            )
            return int(cursor.lastrowid)

    def update_long_job(
        self,
        long_job_id: int,
        status: str,
        result_text: str = "",
        error_text: str = "",
        finished: bool = False,
    ) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                update long_jobs
                set status = ?,
                    result_text = ?,
                    error_text = ?,
                    updated_at = current_timestamp,
                    finished_at = case when ? then current_timestamp else finished_at end
                where id = ?
                """,
                (status, result_text, error_text, bool(finished), long_job_id),
            )

    def get_long_job(self, long_job_id: int) -> LongJob | None:
        with self._connect() as conn:
            row = conn.execute(
                """
                select id, chat_id, prompt, source_message_id, status, result_text,
                       error_text, max_attempts, created_at, updated_at, finished_at
                from long_jobs
                where id = ?
                """,
                (long_job_id,),
            ).fetchone()
        return None if row is None else _long_job_from_row(row)

    def list_long_jobs(self, chat_id: str, limit: int = 10) -> list[LongJob]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                select id, chat_id, prompt, source_message_id, status, result_text,
                       error_text, max_attempts, created_at, updated_at, finished_at
                from long_jobs
                where chat_id = ?
                order by id desc
                limit ?
                """,
                (chat_id, max(1, limit)),
            ).fetchall()
        return [_long_job_from_row(row) for row in rows]

    def create_long_job_attempt(
        self,
        long_job_id: int,
        attempt_number: int,
    ) -> int:
        with self._connect() as conn:
            cursor = conn.execute(
                """
                insert into long_job_attempts (long_job_id, attempt_number, status)
                values (?, ?, 'running')
                """,
                (long_job_id, max(1, int(attempt_number))),
            )
            return int(cursor.lastrowid)

    def update_long_job_attempt(
        self,
        attempt_id: int,
        status: str,
        result_text: str = "",
        error_text: str = "",
        finished: bool = False,
    ) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                update long_job_attempts
                set status = ?,
                    result_text = ?,
                    error_text = ?,
                    updated_at = current_timestamp,
                    finished_at = case when ? then current_timestamp else finished_at end
                where id = ?
                """,
                (status, result_text, error_text, bool(finished), attempt_id),
            )

    def list_long_job_attempts(self, long_job_id: int) -> list[LongJobAttempt]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                select id, long_job_id, attempt_number, status, result_text,
                       error_text, created_at, updated_at, finished_at
                from long_job_attempts
                where long_job_id = ?
                order by attempt_number asc, id asc
                """,
                (long_job_id,),
            ).fetchall()
        return [_long_job_attempt_from_row(row) for row in rows]

    def mark_running_long_jobs_interrupted(self, error_text: str) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                update long_jobs
                set status = 'interrupted',
                    error_text = ?,
                    updated_at = current_timestamp,
                    finished_at = current_timestamp
                where status = 'running'
                """,
                (error_text,),
            )
            conn.execute(
                """
                update long_job_attempts
                set status = 'interrupted',
                    error_text = ?,
                    updated_at = current_timestamp,
                    finished_at = current_timestamp
                where status = 'running'
                """,
                (error_text,),
            )


def _background_job_from_row(row) -> BackgroundJob:
    return BackgroundJob(
        id=int(row[0]),
        chat_id=str(row[1]),
        prompt=str(row[2]),
        source_message_id=None if row[3] is None else str(row[3]),
        status=str(row[4]),
        result_text=str(row[5]),
        error_text=str(row[6]),
        created_at=str(row[7]),
        updated_at=str(row[8]),
        finished_at=None if row[9] is None else str(row[9]),
    )


def _long_job_from_row(row) -> LongJob:
    return LongJob(
        id=int(row[0]),
        chat_id=str(row[1]),
        prompt=str(row[2]),
        source_message_id=None if row[3] is None else str(row[3]),
        status=str(row[4]),
        result_text=str(row[5]),
        error_text=str(row[6]),
        max_attempts=int(row[7]),
        created_at=str(row[8]),
        updated_at=str(row[9]),
        finished_at=None if row[10] is None else str(row[10]),
    )


def _long_job_attempt_from_row(row) -> LongJobAttempt:
    return LongJobAttempt(
        id=int(row[0]),
        long_job_id=int(row[1]),
        attempt_number=int(row[2]),
        status=str(row[3]),
        result_text=str(row[4]),
        error_text=str(row[5]),
        created_at=str(row[6]),
        updated_at=str(row[7]),
        finished_at=None if row[8] is None else str(row[8]),
    )
